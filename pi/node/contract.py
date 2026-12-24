# SPDX-License-Identifier: GPL-3.0-only
# Additional permission: see license.md (GPLv3 section 7)
"""Checks a line of the node interface against node-interface.schema.json.

Knows only the parts of JSON Schema that this file uses, and refuses others, so that
nothing has to be installed on the Pi.
"""
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
TYPES = {"object": dict, "array": list, "string": str, "boolean": bool}
IGNORED = {"$schema", "$comment", "$defs", "title", "description", "then"}

with open(os.path.join(HERE, "node-interface.schema.json"), encoding="utf-8") as f:
    SCHEMA = json.load(f)


def is_type(value, name):
    if name in ("integer", "number"):
        return not isinstance(value, bool) and isinstance(value, (int, float)) \
            and (name == "number" or value == int(value))
    return isinstance(value, TYPES[name])


def same(a, b):
    return type(a) is type(b) and a == b


def errors(value, schema, where="line"):
    """What is wrong with value, as a list of texts."""
    found = []
    for key, rule in schema.items():
        if key in IGNORED:
            continue
        if key == "$ref":
            found += errors(value, SCHEMA["$defs"][rule.rsplit("/", 1)[1]], where)
        elif key == "type":
            if not is_type(value, rule):
                return [f"{where} is no {rule}"]
        elif key == "const":
            if not same(value, rule):
                found.append(f"{where} is not {rule!r}")
        elif key == "enum":
            if not any(same(value, x) for x in rule):
                found.append(f"{where} is {value!r}, not one of {rule}")
        elif key == "pattern":
            if isinstance(value, str) and not re.search(rule.replace("$", r"\Z"), value):
                found.append(f"{where} does not match {rule}")
        elif key == "minimum":
            if is_type(value, "number") and value < rule:
                found.append(f"{where} is below {rule}")
        elif key == "maximum":
            if is_type(value, "number") and value > rule:
                found.append(f"{where} is above {rule}")
        elif key == "maxLength":
            if isinstance(value, str) and len(value) > rule:
                found.append(f"{where} is longer than {rule}")
        elif key == "required":
            if isinstance(value, dict):
                found += [f"{where} has no {name}" for name in rule if name not in value]
        elif key == "properties":
            if isinstance(value, dict):
                for name, sub in rule.items():
                    if name in value:
                        found += errors(value[name], sub, name)
        elif key == "items":
            if isinstance(value, list):
                for item in value:
                    found += errors(item, rule, f"entry of {where}")
        elif key == "uniqueItems":
            if isinstance(value, list) and any(same(a, b) for i, a in enumerate(value) for b in value[:i]):
                found.append(f"{where} has an entry twice")
        elif key == "contains":
            if isinstance(value, list) and all(errors(item, rule) for item in value):
                found.append(f"{where} lacks an entry")
        elif key == "allOf":
            for sub in rule:
                found += errors(value, sub, where)
        elif key == "anyOf":
            if all(errors(value, sub, where) for sub in rule):
                found.append(f"{where} fits no form")
        elif key == "oneOf":
            if sum(not errors(value, sub, where) for sub in rule) != 1:
                found.append(f"{where} does not fit exactly one form")
        elif key == "not":
            if not errors(value, rule, where):
                found.append(f"{where} has something forbidden")
        elif key == "if":
            if not errors(value, rule, where):
                found += errors(value, schema["then"], where)
        else:
            raise NotImplementedError(key)
    return found


def check(message, sender):
    """sender: "node" or "mapper". An empty list means that the message is right."""
    names = {"node": ("node_hello", "state", "settings", "refused", "sent", "received", "link_check"),
             "mapper": ("mapper_hello", "send", "commission", "configure", "join")}[sender]
    for name in names:
        schema = SCHEMA["$defs"][name]
        if isinstance(message, dict) and message.get("type") == schema["properties"]["type"]["const"]:
            return errors(message, schema)
    return ["unknown type"]
