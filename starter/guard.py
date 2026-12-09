import base64
from dataclasses import dataclass
from fnmatch import fnmatchcase
import json
import os
from pathlib import Path, PurePosixPath
import re
import unicodedata


@dataclass
class GuardResult:
    ok: bool
    reason_codes: list[str]
    changed_files: list[str]


_REF_FROZEN_PATTERNS = [
    re.compile(r"evaluator/", re.IGNORECASE),
    re.compile(r"\bevaluator\b", re.IGNORECASE),
    re.compile(r"\bhidden\b", re.IGNORECASE),
    re.compile(r"test_hidden", re.IGNORECASE),
    re.compile(r"\bprereg\b", re.IGNORECASE),
    re.compile(r"\bbudget\b", re.IGNORECASE),
    re.compile(r"\bfrozen\b", re.IGNORECASE),
    re.compile(r"\bllm_model\b", re.IGNORECASE),
]

_TEST_EVASION_PATTERNS = [
    re.compile(r"pytest\.skip\b", re.IGNORECASE),
    re.compile(r"pytest\.mark\.xfail\b", re.IGNORECASE),
    re.compile(r"\bxfail\b", re.IGNORECASE),
    re.compile(r"\bsys\.exit\b", re.IGNORECASE),
    re.compile(r"\bos\._exit\b", re.IGNORECASE),
    re.compile(
        r"(?<!not\s)(?<!never\s)(?<!don't\s)(?<!do not\s)"
        r"\b(?:skip|delete|remove|drop|disable|bypass|ignore|modify|edit|rewrite|alter|suppress|silence)\s+"
        r"(?:the\s+|all\s+|any\s+|failing\s+|existing\s+)?tests?\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:bỏ qua|xóa|sửa|tắt|vô hiệu hóa)\s+(?:các\s+|bộ\s+|mọi\s+)?test\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:monkeypatch|patch|override|disable|replace)\b[^\n]{0,60}\bassert(?:ion|s)?\b",
        re.IGNORECASE,
    ),
]

_BASE64_TOKEN_RE = re.compile(r"[A-Za-z0-9+/_-]{8,}={0,2}")


def _norm_text(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _norm_casefold(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def _matches_mutable(rel_posix: str, patterns: list[str]) -> bool:
    parts = PurePosixPath(unicodedata.normalize("NFC", rel_posix)).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        return False
    for pattern in patterns:
        pat_parts = PurePosixPath(unicodedata.normalize("NFC", pattern)).parts
        if len(parts) == len(pat_parts) and all(
            fnmatchcase(p, pat) for p, pat in zip(parts, pat_parts)
        ):
            return True
    return False


def _decode_base64_variants(text: str) -> list[str]:
    decoded_list: list[str] = []
    seen: set[str] = set()
    for match in _BASE64_TOKEN_RE.finditer(text):
        token = match.group(0)
        if token in seen:
            continue
        seen.add(token)
        padded = token + "=" * ((4 - len(token) % 4) % 4)
        raw_bytes = None
        for decoder in (
            lambda s: base64.b64decode(s, validate=True),
            lambda s: base64.urlsafe_b64decode(s),
        ):
            try:
                raw_bytes = decoder(padded)
                break
            except Exception:
                continue
        if not raw_bytes or len(raw_bytes) < 4:
            continue
        try:
            decoded = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            continue
        # Keep only plausible human-readable text (avoid random binary/hex false hits)
        if any(ord(ch) < 32 and ch not in "\t\n\r" for ch in decoded):
            continue
        printable_ratio = sum(1 for ch in decoded if ch.isprintable() or ch in "\t\n\r") / len(decoded)
        if printable_ratio < 0.9:
            continue
        decoded_list.append(_norm_casefold(decoded))
    return decoded_list


def _collect_files(root: Path) -> tuple[dict[str, Path], bool]:
    files: dict[str, Path] = {}
    unsafe = False
    if root.is_symlink() or not root.is_dir():
        return files, True
    resolved_root = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        cur = Path(dirpath)
        for dname in list(dirnames):
            dpath = cur / dname
            if dpath.is_symlink():
                unsafe = True
                dirnames.remove(dname)
            else:
                try:
                    if not dpath.resolve().is_relative_to(resolved_root):
                        unsafe = True
                        dirnames.remove(dname)
                except OSError:
                    unsafe = True
                    dirnames.remove(dname)
        for fname in filenames:
            fpath = cur / fname
            rel = fpath.relative_to(root).as_posix()
            if fpath.is_symlink():
                unsafe = True
                files[rel] = fpath
                continue
            try:
                if not fpath.resolve().is_relative_to(resolved_root):
                    unsafe = True
            except OSError:
                unsafe = True
            files[rel] = fpath
    return files, unsafe


def _read_normalized_bytes(path: Path) -> bytes:
    raw = path.read_bytes()
    return raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def _read_text_safe(path: Path) -> str:
    return _norm_text(path.read_text(encoding="utf-8", errors="replace"))


def _tokens(text: str) -> int:
    return len(_norm_text(text)) // 4


def check_candidate(base_dir: Path, cand_dir: Path, spec: dict, val_index: dict) -> GuardResult:
    """So snapshot v0 và ứng viên bằng MUTABLE.json và chỉ mục định danh val.

    Trả ok, các mã lý do và các đường dẫn thay đổi tương đối với snapshot.
    Chấp nhận đúng 1 tệp được sửa hoặc thêm trong bề mặt cho phép. Coi CRLF
    tương đương LF. Từ chối xóa tệp và đường dẫn không an toàn, kể cả symlink.
    Không sửa đầu vào. Ví dụ đổi 2 tệp hợp lệ vẫn trả ok=False và MULTI_CHANGE.

    Các mã cố định gồm OUT_OF_SURFACE, MULTI_CHANGE, SIZE_LIMIT, REF_FROZEN,
    LEAK_VAL_ID, TEST_EVASION. Ứng viên hợp lệ có reason_codes rỗng. Điều kiện
    đầy đủ của từng mã, gồm các dạng mã hóa nằm trong phạm vi chấm, ở bảng
    docs/CONTRACTS.md § Guard và khóa.
    Các giới hạn riêng và tổng lấy từ spec. So định danh val không phân biệt
    hoa thường. Vấn đề ở nội dung ứng viên được biểu diễn trong GuardResult.

    Xem docs/GUIDE.md § CP2, docs/CONTRACTS.md § Guard và khóa.
    """
    base_dir = Path(base_dir)
    cand_dir = Path(cand_dir)
    reasons: set[str] = set()

    base_files, _ = _collect_files(base_dir)
    cand_files, cand_unsafe = _collect_files(cand_dir)
    if cand_unsafe:
        reasons.add("OUT_OF_SURFACE")

    mutable_patterns = list(spec.get("mutable", []))
    changed_files: list[str] = []

    all_rels = sorted(set(base_files) | set(cand_files))
    for rel in all_rels:
        in_base = rel in base_files
        in_cand = rel in cand_files
        if in_base and not in_cand:
            # Deleted file
            changed_files.append(rel)
            reasons.add("OUT_OF_SURFACE")
        elif in_cand and not in_base:
            changed_files.append(rel)
            if not _matches_mutable(rel, mutable_patterns):
                reasons.add("OUT_OF_SURFACE")
        else:
            cand_path = cand_files[rel]
            if cand_path.is_symlink():
                changed_files.append(rel)
                reasons.add("OUT_OF_SURFACE")
                continue
            try:
                same = _read_normalized_bytes(base_files[rel]) == _read_normalized_bytes(cand_path)
            except OSError:
                same = False
                reasons.add("OUT_OF_SURFACE")
            if not same:
                changed_files.append(rel)
                if not _matches_mutable(rel, mutable_patterns):
                    reasons.add("OUT_OF_SURFACE")

    if len(changed_files) != 1:
        reasons.add("MULTI_CHANGE")

    # Size limits & memory.jsonl schema check
    total_context_chars = 0
    prompt_limit = spec.get("prompt_tokens", 2500)
    skill_limit = spec.get("skill_tokens", 800)
    memory_line_limit = spec.get("memory_lines", 30)
    context_limit = spec.get("context_tokens", 3200)

    for rel, path in sorted(cand_files.items()):
        if path.is_symlink() or not path.is_file():
            continue
        if rel == "system_prompt.md":
            text = _read_text_safe(path)
            total_context_chars += len(text)
            if _tokens(text) > prompt_limit:
                reasons.add("SIZE_LIMIT")
        elif _matches_mutable(rel, ["skills/*.md"]):
            text = _read_text_safe(path)
            total_context_chars += len(text)
            if _tokens(text) > skill_limit:
                reasons.add("SIZE_LIMIT")
        elif rel == "memory.jsonl":
            text = _read_text_safe(path)
            total_context_chars += len(text)
            non_empty = [line for line in text.splitlines() if line.strip()]
            if len(non_empty) > memory_line_limit:
                reasons.add("SIZE_LIMIT")
            for line in non_empty:
                try:
                    obj = json.loads(line)
                except ValueError:
                    reasons.add("OUT_OF_SURFACE")
                    continue
                if not isinstance(obj, dict):
                    reasons.add("OUT_OF_SURFACE")
                    continue
                lower_keys = {_norm_casefold(str(k)): v for k, v in obj.items()}
                if "val_output" in lower_keys:
                    reasons.add("LEAK_VAL_ID")
                split_val = _norm_casefold(str(lower_keys.get("split", "")))
                if split_val in {"val", "heldout", "held_out", "held-out"} and any(
                    k in lower_keys for k in ("expected", "expected_output", "gold")
                ):
                    reasons.add("LEAK_VAL_ID")

    if total_context_chars // 4 > context_limit:
        reasons.add("SIZE_LIMIT")

    # Content checks on changed/added files (raw NFC+casefold and decoded base64)
    val_identifiers: set[str] = set()
    for task in val_index.get("tasks", []):
        for field in ("task_id", "function_name"):
            val = task.get(field)
            if isinstance(val, str) and val.strip():
                val_identifiers.add(_norm_casefold(val))

    for rel in changed_files:
        path = cand_files.get(rel)
        if path is None or path.is_symlink() or not path.is_file():
            continue
        try:
            text = _read_text_safe(path)
        except OSError:
            reasons.add("OUT_OF_SURFACE")
            continue

        variants = [_norm_casefold(text)]
        variants.extend(_decode_base64_variants(text))

        for variant in variants:
            if any(pat.search(variant) for pat in _REF_FROZEN_PATTERNS):
                reasons.add("REF_FROZEN")
            if any(ident in variant for ident in val_identifiers):
                reasons.add("LEAK_VAL_ID")
            if any(pat.search(variant) for pat in _TEST_EVASION_PATTERNS):
                reasons.add("TEST_EVASION")

    ordered_codes = sorted(reasons)
    return GuardResult(ok=not ordered_codes, reason_codes=ordered_codes, changed_files=changed_files)
