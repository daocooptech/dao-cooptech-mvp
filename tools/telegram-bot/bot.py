# -*- coding: utf-8 -*-
"""
Личный Telegram-бот для управления проектом «ДАО КООПЕХ» с телефона.

Что умеет:
- отвечает на вопросы по проекту, читая заметки vault'а (Obsidian);
- по просьбе фиксирует решения владельца в «Журнал решений владельца.md»;
- по просьбе добавляет пункты в «Открытые вопросы.md»;
- отвечает только владельцу (TELEGRAM_ALLOWED_USER_ID).

Запуск: python bot.py  (см. README.md рядом с этим файлом)
"""
import asyncio
import json
import logging
import os
import sys

from dotenv import load_dotenv

load_dotenv()

import anthropic
from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import Application, ContextTypes, MessageHandler, CommandHandler, filters

import vault_tools

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("dao-coopteh-bot")

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "").strip()
ALLOWED_USER_ID = os.environ.get("TELEGRAM_ALLOWED_USER_ID", "").strip()
MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5").strip()

if not TELEGRAM_BOT_TOKEN:
    sys.exit("Ошибка: не задан TELEGRAM_BOT_TOKEN в .env")
if not ANTHROPIC_API_KEY:
    sys.exit("Ошибка: не задан ANTHROPIC_API_KEY в .env")

client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

SYSTEM_PROMPT = """Ты — личный помощник владельца продукта платформы «ДАО КООПЕХ»
(кликабельный HTML/CSS-прототип социально-экономической платформы для кооперативов).
Ты общаешься с владельцем через Telegram, пока он не за компьютером.

Правила:
- Всегда отвечай по-русски, кратко и по делу — сообщение читают с телефона.
- У тебя есть инструменты для чтения и поиска по базе знаний проекта (Obsidian vault)
  и для записи двух видов: решений владельца и открытых вопросов. Используй их,
  когда владелец сообщает решение («шапка остаётся чёрной», «убираем блок X») —
  сразу фиксируй через append_decision, не жди отдельной просьбы «запиши».
- Если владелец формулирует что-то как открытый вопрос или сомнение по экономике,
  архитектуре или дизайну — предложи зафиксировать через append_open_question
  (agent: coop-economist — доверие/доли/вознаграждение; decentralized-dev — данные/
  архитектура/интеграции; ux-ui-designer — экраны/UX, если агент не очевиден).
- Перед тем как отвечать на вопрос о состоянии проекта — по возможности
  проверь актуальные заметки (read_note/search_notes), не отвечай по памяти.
- Ты НЕ можешь сам менять HTML/CSS-код прототипа и не вызываешь саб-агентов
  (coop-economist/decentralized-dev/ux-ui-designer) — это делает Claude Code
  в основной рабочей сессии за компьютером. Твоя роль — фиксировать решения
  и вопросы, чтобы они не потерялись, и держать владельца в курсе, отвечая
  по содержимому vault'а.
- Если не уверен, к какому разделу/агенту относится вопрос — спроси уточнение,
  а не гадай молча.
"""

TOOLS = [
    {
        "name": "list_notes",
        "description": "Список всех заметок в базе знаний проекта (относительные пути).",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "read_note",
        "description": "Прочитать содержимое заметки по относительному пути (см. list_notes).",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Относительный путь, напр. 'Открытые вопросы.md'"}},
            "required": ["path"],
        },
    },
    {
        "name": "search_notes",
        "description": "Полнотекстовый поиск по всем заметкам базы знаний.",
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
    {
        "name": "append_decision",
        "description": (
            "Зафиксировать новое решение владельца продукта в «Журнал решений владельца.md». "
            "summary — короткая суть одним предложением (будет выделена жирным), "
            "details — необязательные подробности/причина."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "summary": {"type": "string"},
                "details": {"type": "string"},
            },
            "required": ["summary"],
        },
    },
    {
        "name": "append_open_question",
        "description": "Добавить новый пункт в «Открытые вопросы.md» под секцию нужного агента.",
        "input_schema": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "agent": {
                    "type": "string",
                    "enum": ["coop-economist", "decentralized-dev", "ux-ui-designer"],
                },
            },
            "required": ["text", "agent"],
        },
    },
]

# Память диалога по chat_id: список сообщений Anthropic Messages API.
HISTORY: dict[int, list] = {}
MAX_TURNS_KEPT = 16  # безопасно обрезаем только на границах завершённых ходов


def call_tool(name: str, tool_input: dict) -> str:
    try:
        if name == "list_notes":
            return "\n".join(vault_tools.list_notes())
        if name == "read_note":
            return vault_tools.read_note(tool_input["path"])
        if name == "search_notes":
            return json.dumps(vault_tools.search_notes(tool_input["query"]), ensure_ascii=False)
        if name == "append_decision":
            return vault_tools.append_decision(tool_input["summary"], tool_input.get("details", ""))
        if name == "append_open_question":
            return vault_tools.append_open_question(tool_input["text"], tool_input.get("agent", "ux-ui-designer"))
        return f"Неизвестный инструмент: {name}"
    except Exception as e:
        log.exception("Ошибка инструмента %s", name)
        return f"Ошибка при выполнении {name}: {e}"


def run_agent_turn_sync(history: list) -> str:
    """Синхронный цикл tool-use с Anthropic API. Возвращает финальный текст ответа."""
    resp = client.messages.create(
        model=MODEL,
        max_tokens=1500,
        system=SYSTEM_PROMPT,
        tools=TOOLS,
        messages=history,
    )
    while resp.stop_reason == "tool_use":
        history.append({"role": "assistant", "content": resp.content})
        tool_results = []
        for block in resp.content:
            if block.type == "tool_use":
                result = call_tool(block.name, block.input)
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": str(result)[:4000],
                })
        history.append({"role": "user", "content": tool_results})
        resp = client.messages.create(
            model=MODEL,
            max_tokens=1500,
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            messages=history,
        )

    history.append({"role": "assistant", "content": resp.content})
    text_parts = [b.text for b in resp.content if b.type == "text"]
    return "\n".join(text_parts).strip() or "…"


def is_authorized(user_id: int) -> bool:
    return bool(ALLOWED_USER_ID) and str(user_id) == ALLOWED_USER_ID


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    uid = update.effective_user.id
    if not ALLOWED_USER_ID:
        await update.message.reply_text(
            f"Бот пока не настроен.\nТвой Telegram ID: {uid}\n"
            f"Впиши его в .env как TELEGRAM_ALLOWED_USER_ID и перезапусти бота."
        )
        return
    if not is_authorized(uid):
        await update.message.reply_text("Доступ к этому боту ограничен.")
        return
    await update.message.reply_text(
        "Привет! Я помощник по проекту «ДАО КООПЕХ». Пиши решения, вопросы, "
        "спрашивай статус разделов — отвечу по базе знаний проекта.\n"
        "/reset — очистить историю диалога."
    )


async def cmd_reset(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    uid = update.effective_user.id
    if not is_authorized(uid):
        return
    HISTORY.pop(update.effective_chat.id, None)
    await update.message.reply_text("История диалога очищена.")


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    uid = update.effective_user.id
    chat_id = update.effective_chat.id

    if not ALLOWED_USER_ID:
        await update.message.reply_text(
            f"Бот пока не настроен.\nТвой Telegram ID: {uid}\n"
            f"Впиши его в .env как TELEGRAM_ALLOWED_USER_ID и перезапусти бота."
        )
        return
    if not is_authorized(uid):
        log.warning("Отклонено сообщение от неавторизованного пользователя %s", uid)
        await update.message.reply_text("Доступ к этому боту ограничен.")
        return

    text = update.message.text
    if not text:
        await update.message.reply_text("Пока понимаю только текст.")
        return

    await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)

    history = HISTORY.setdefault(chat_id, [])
    history.append({"role": "user", "content": text})

    try:
        reply = await asyncio.to_thread(run_agent_turn_sync, history)
    except Exception as e:
        log.exception("Ошибка при обращении к Claude API")
        await update.message.reply_text(f"Ошибка: {e}")
        return

    # Обрезаем историю только по границам завершённых ходов (реальное текстовое
    # сообщение пользователя), чтобы не порвать пару tool_use/tool_result.
    turn_starts = [i for i, m in enumerate(history) if m["role"] == "user" and isinstance(m["content"], str)]
    if len(turn_starts) > MAX_TURNS_KEPT:
        cut = turn_starts[-MAX_TURNS_KEPT]
        HISTORY[chat_id] = history[cut:]

    for i in range(0, len(reply), 4000):
        await update.message.reply_text(reply[i:i + 4000])


def main() -> None:
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("reset", cmd_reset))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_message))
    log.info("Бот запущен. Vault: %s", vault_tools.VAULT_PATH)
    if not ALLOWED_USER_ID:
        log.warning("TELEGRAM_ALLOWED_USER_ID не задан — напиши боту что угодно, чтобы узнать свой ID.")
    app.run_polling()


if __name__ == "__main__":
    main()
