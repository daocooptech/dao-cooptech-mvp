# -*- coding: utf-8 -*-
"""
Функции для чтения и записи в Obsidian vault проекта «ДАО КООПЕХ».
Работают напрямую с файлами на диске (без MCP — этот скрипт запускается
как отдельный процесс, вне сессии Claude Code).
"""
import os
import re
import datetime as dt
from pathlib import Path

VAULT_PATH = Path(os.environ.get(
    "VAULT_PATH",
    r"C:\Users\FreeBook\Documents\Obsidian\Vault",
))

DECISIONS_NOTE = "Журнал решений владельца.md"
QUESTIONS_NOTE = "Открытые вопросы.md"

QUESTION_SECTIONS = {
    "coop-economist": "## → coop-economist",
    "decentralized-dev": "## → decentralized-dev",
    "ux-ui-designer": "## → ux-ui-designer / продуктовые решения (без привязки к конкретному агенту)",
}


def _today_str() -> str:
    return dt.date.today().isoformat()


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def list_notes() -> list[str]:
    """Список всех заметок vault'а (относительные пути)."""
    out = []
    for p in VAULT_PATH.rglob("*.md"):
        if ".obsidian" in p.parts:
            continue
        out.append(str(p.relative_to(VAULT_PATH)).replace("\\", "/"))
    return sorted(out)


def read_note(rel_path: str, max_chars: int = 6000) -> str:
    """Читает заметку по относительному пути. Обрезает длинные заметки."""
    path = (VAULT_PATH / rel_path).resolve()
    if VAULT_PATH.resolve() not in path.parents and path != VAULT_PATH.resolve():
        return "Ошибка: путь вне vault'а."
    if not path.exists():
        return f"Заметка не найдена: {rel_path}"
    text = _read(path)
    if len(text) > max_chars:
        return text[:max_chars] + f"\n\n…[обрезано, всего {len(text)} симв.]"
    return text


def search_notes(query: str, limit: int = 20) -> list[dict]:
    """Простой полнотекстовый поиск (регистронезависимый) по всем заметкам."""
    query_low = query.lower()
    results = []
    for rel in list_notes():
        path = VAULT_PATH / rel
        try:
            text = _read(path)
        except Exception:
            continue
        for i, line in enumerate(text.split("\n"), start=1):
            if query_low in line.lower():
                results.append({"path": rel, "line": i, "text": line.strip()[:200]})
                if len(results) >= limit:
                    return results
    return results


def append_decision(summary: str, details: str = "") -> str:
    """
    Добавляет новую запись в «Журнал решений владельца.md» — сверху,
    сразу под заголовком, в формате `## ГГГГ-ММ-ДД (N)` как принято в vault'е.
    """
    path = VAULT_PATH / DECISIONS_NOTE
    text = _read(path)
    today = _today_str()

    count = len(re.findall(rf"^## {re.escape(today)}(?: \(\d+\))?\s*$", text, flags=re.M))
    idx = count + 1
    heading = f"## {today}" if idx == 1 else f"## {today} ({idx})"

    body = f"**{summary.strip()}**"
    if details.strip():
        body += f" {details.strip()}"
    entry = f"{heading}\n\n{body}\n\n"

    title_marker = "# Журнал решений владельца продукта"
    pos = text.find(title_marker)
    if pos == -1:
        new_text = entry + text
    else:
        insert_at = pos + len(title_marker)
        # пропустить перевод строки сразу после заголовка
        while insert_at < len(text) and text[insert_at] == "\n":
            insert_at += 1
        new_text = text[:insert_at] + "\n" + entry + text[insert_at:]

    _write(path, new_text)
    return f"Записано в «{DECISIONS_NOTE}»: {heading}"


def append_open_question(text_q: str, agent: str = "ux-ui-designer") -> str:
    """
    Добавляет новый пункт в «Открытые вопросы.md» под секцию нужного агента
    (coop-economist / decentralized-dev / ux-ui-designer).
    """
    path = VAULT_PATH / QUESTIONS_NOTE
    content = _read(path)
    header = QUESTION_SECTIONS.get(agent, QUESTION_SECTIONS["ux-ui-designer"])

    pos = content.find(header)
    line_item = f"- [ ] {text_q.strip()}\n"
    if pos == -1:
        new_content = content.rstrip("\n") + f"\n\n{header}\n\n{line_item}"
    else:
        line_end = content.find("\n", pos)
        insert_at = line_end + 1 if line_end != -1 else len(content)
        while insert_at < len(content) and content[insert_at] == "\n":
            insert_at += 1
        new_content = content[:insert_at] + line_item + content[insert_at:]

    _write(path, new_content)
    return f"Записано в «{QUESTIONS_NOTE}», раздел {agent}"
