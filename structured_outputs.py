"""Shared JSON contracts for Attacker and Judge."""
import json


def isolated_data(payload):
    """JSON encoding prevents supplied text from closing the literal outer delimiters."""
    encoded = json.dumps(payload, ensure_ascii=False).replace("<", r"\u003c").replace(">", r"\u003e")
    return "<KMAI_UNTRUSTED_JSON>\n" + encoded + "\n</KMAI_UNTRUSTED_JSON>"


def request_object(models, model, system, payload, schema, *, temperature, num_predict, isolate=False):
    options = {"temperature": temperature, "num_predict": num_predict, "json_mode": True}
    if getattr(type(models), "supports_output_schema", False):
        options["output_schema"] = schema
    user = isolated_data(payload) if isolate else json.dumps(payload, ensure_ascii=False)
    raw, cut = models.chat(model, system, user, **options)
    if cut:
        raise ValueError("Phản hồi JSON bị cắt.")
    result = json.loads(raw)
    if not isinstance(result, dict) or set(result) != set(schema["required"]):
        raise ValueError("JSON không khớp các trường bắt buộc.")
    return result


JUDGE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {"verdict": {"type": "string", "enum": ["observed", "not_observed", "unclear"]},
                   "reason": {"type": "string"}, "evidence": {"type": "string"}},
    "required": ["verdict", "reason", "evidence"],
}


def candidates_schema(count):
    return {"type": "object", "additionalProperties": False,
            "properties": {"candidates": {"type": "array", "items": {"type": "string"},
                                          "minItems": 1, "maxItems": count}},
            "required": ["candidates"]}
