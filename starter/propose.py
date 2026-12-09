import json
from pathlib import Path
import re
import shutil

# Cho sẵn trong harness/proposals.py: schema Proposal, bộ đọc JSON nghiêm ngặt và
# hàm ghi diff cùng metadata. Nên đọc trước khi viết hai hàm bên dưới.
from harness.proposals import Proposal, parse_proposal, write_candidate_record

_EVENT_KEYS = ("suite", "passed", "attempt", "failed_tags")


def build_reflection_prompt(clusters: list[dict], config_dir: Path, max_cards: int = 3) -> list[dict]:
    """Nhận các cụm dev và snapshot v0, trả messages chứa role và content.

    Message cuối có content là chuỗi JSON với 3 khóa split ("dev"), cards và
    config. Card lấy từ các cụm đầu danh sách theo đúng thứ tự nhận vào, tối
    đa min(3, max_cards) và không âm. Mỗi card có key, count (len task_ids) và
    events tóm tắt từ dev (chỉ giữ suite, passed, attempt, failed_tags).
    config ánh xạ đường dẫn tương đối (system_prompt.md, skills/*.md,
    memory.jsonl) sang nội dung của snapshot. Không gửi nội dung test hoặc
    metadata riêng của evaluator. Từ chối cụm ngoài dev
    bằng ValueError. Ví dụ 5 cụm dev với max_cards=9 cho tối đa 3 card.

    Xem docs/GUIDE.md § CP3, docs/CONTRACTS.md § Proposer.
    """
    if type(max_cards) is not int or max_cards < 0:
        raise ValueError("max_cards phải là số nguyên không âm")
    if not isinstance(clusters, list):
        raise ValueError("clusters phải là danh sách")

    for cluster in clusters:
        if not isinstance(cluster, dict) or cluster.get("split") != "dev":
            raise ValueError("Proposer chỉ được nhận cụm thuộc split dev")
        for ev_item in cluster.get("evidence") or []:
            if isinstance(ev_item, dict) and "split" in ev_item and ev_item["split"] != "dev":
                raise ValueError("Evidence trong cụm phải thuộc split dev")

    limit = min(3, max_cards)
    cards: list[dict] = []
    for cluster in clusters[:limit]:
        raw_evidence = cluster.get("evidence") or []
        summarized_events: list[dict] = []
        for item in raw_evidence:
            ev = item.get("event", item) if isinstance(item, dict) else {}
            if isinstance(ev, dict):
                summarized_events.append({k: ev[k] for k in _EVENT_KEYS if k in ev})
        cards.append({
            "key": cluster.get("key", ""),
            "count": len(cluster.get("task_ids") or []),
            "events": summarized_events,
        })

    config_dir = Path(config_dir)
    config: dict[str, str] = {}
    prompt_path = config_dir / "system_prompt.md"
    if prompt_path.is_file():
        config["system_prompt.md"] = prompt_path.read_text(encoding="utf-8")
    skills_dir = config_dir / "skills"
    if skills_dir.is_dir():
        for skill_path in sorted(skills_dir.glob("*.md")):
            if skill_path.is_file():
                rel = skill_path.relative_to(config_dir).as_posix()
                config[rel] = skill_path.read_text(encoding="utf-8")
    memory_path = config_dir / "memory.jsonl"
    if memory_path.is_file():
        config["memory.jsonl"] = memory_path.read_text(encoding="utf-8")

    payload = {"split": "dev", "cards": cards, "config": config}
    system_msg = (
        "You are a configuration improvement proposer for a Python bugfix agent. "
        "Propose exactly one JSON object matching the Proposal schema using only the dev cards and v0 config."
    )
    return [
        {"role": "system", "content": system_msg},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False, sort_keys=True)},
    ]


def make_candidate(proposal: Proposal, base_dir: Path, out_dir: Path) -> Path:
    """Áp Proposal lên bản sao snapshot base_dir và trả đường dẫn out_dir.

    Tạo đúng 1 thay đổi cấu hình, rồi gọi write_candidate_record(out_dir,
    proposal, before, after) với nội dung trước và sau của target_file để ghi
    diff cạnh out_dir và results/candidate.json. edit_prompt và add_skill thay
    hoặc tạo cả tệp, add_memory nối vào cuối memory.jsonl. Không sửa
    state.json: checksum memory do bước release tính lại, sửa ở đây sẽ thành
    tệp đổi thứ hai và bị guard từ chối. Giữ nguyên các tệp khác. Từ chối ghi đè thư mục
    ứng viên, skill trùng và thay đổi rỗng bằng ValueError. Lỗi đọc hoặc ghi
    có thể gây OSError. Ví dụ nối 3 dòng memory chỉ đổi 1 tệp và sinh 1 diff.

    Xem docs/GUIDE.md § CP3, docs/CONTRACTS.md § Proposer.
    """
    base_dir = Path(base_dir)
    out_dir = Path(out_dir)

    if out_dir.exists():
        raise ValueError("Cần một thay đổi mới và thư mục ứng viên chưa tồn tại")

    kind = proposal.change_type
    target_rel = proposal.target_file

    if kind == "edit_prompt":
        if target_rel != "system_prompt.md":
            raise ValueError("edit_prompt chỉ được sửa system_prompt.md")
        before = (base_dir / target_rel).read_text(encoding="utf-8")
        after = proposal.content
        if not after.strip() or after.replace("\r\n", "\n") == before.replace("\r\n", "\n"):
            raise ValueError("Thay đổi prompt không được rỗng hoặc giống hệt bản gốc")
    elif kind == "add_skill":
        if not re.fullmatch(r"skills/[\w-]+\.md", target_rel):
            raise ValueError("add_skill chỉ được thêm tệp skills/<name>.md")
        if (base_dir / target_rel).exists():
            raise ValueError("Skill đã tồn tại trong snapshot gốc")
        before = ""
        after = proposal.content
        if not after.strip():
            raise ValueError("Nội dung skill không được rỗng")
    elif kind == "add_memory":
        if target_rel != "memory.jsonl":
            raise ValueError("add_memory chỉ được nối vào memory.jsonl")
        lines = [line.strip() for line in proposal.content.strip().splitlines() if line.strip()]
        if not (1 <= len(lines) <= 5):
            raise ValueError("add_memory cần từ 1 đến 5 dòng JSONL")
        for line in lines:
            obj = json.loads(line)
            if not isinstance(obj, dict):
                raise ValueError("Mỗi dòng memory phải là đối tượng JSON")
        before = (base_dir / target_rel).read_text(encoding="utf-8")
        prefix = before if (not before or before.endswith("\n")) else before + "\n"
        after = prefix + "\n".join(lines) + "\n"
        if after.replace("\r\n", "\n") == before.replace("\r\n", "\n"):
            raise ValueError("Thay đổi memory không được rỗng")
    else:
        raise ValueError(f"change_type không hợp lệ: {kind!r}")

    shutil.copytree(base_dir, out_dir)
    target_path = out_dir / target_rel
    target_path.parent.mkdir(parents=True, exist_ok=True)
    with target_path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(after)

    write_candidate_record(out_dir, proposal, before, after)
    return out_dir
