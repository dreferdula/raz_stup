"""Достаёт JSON из ответа модели.

Модель иногда оборачивает JSON в ```json … ``` или добавляет фразу до или после.
Берём первый сбалансированный объект или массив, учитывая строки и экранирование.
"""

import json


class BadJSON(ValueError):
    pass


def extract_json(text: str):
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    starts = [i for i in (text.find("{"), text.find("[")) if i >= 0]
    if not starts:
        raise BadJSON("в ответе нет JSON")
    start = min(starts)
    opener = text[start]
    closer = "}" if opener == "{" else "]"
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start : i + 1])
                except json.JSONDecodeError as e:
                    raise BadJSON(f"JSON повреждён: {e.msg}") from e
    raise BadJSON("JSON обрывается: нет закрывающей скобки")
