"""Load common task instructions separately from the four interview profiles."""
import hashlib
import json
from pathlib import Path
from string import Formatter

CONFIG_PATH = Path(__file__).parent / "resource" / "Task_prompt.json"
PROFILE_PATH = CONFIG_PATH.with_name("Personalization_prompt.json")
TASKS = ("scenario", "reason", "action")
STAGES = ("stage_1", "stage_2", "stage_3")
STAGE_KEY = dict(zip(TASKS, STAGES))
SUPPORT = ("clarify", "assist")
DEM_KEYS = {"DEM_RESID", "DEM_AGE", "DEM_GENDER", "DEM_EDU", "DEM_INCOME"}
PROFILE_FIELDS = {
    "generic": set(),
    "personalized_demo": DEM_KEYS,
    "personalized": {"AVG_SE_level"},
    "personalized_combined": DEM_KEYS | {"AVG_SE_level"},
}


def scenario_quantity(count):
    return {1: "一个", 2: "两个", 3: "三个"}.get(count, f"{count} 个")


def completed_steps(history):
    """Only accepted answers advance the task. Pre-v9 transcripts had one answer per step."""
    return sum(m["role"] == "user" and m.get("validation", {}).get("decision", "accept") == "accept"
               for m in history)


def stage_answers(history):
    """Keep every substantive contribution, in order, grouped by the stage it belongs to."""
    groups = [[] for _ in TASKS]
    index = 0
    for message in history:
        if message["role"] != "user":
            continue
        decision = message.get("validation", {}).get("decision", "accept")
        if decision in ("continue", "accept"):
            groups[index].append(message["content"])
            if decision == "accept":
                index += 1
    return groups


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"JSON 重复字段 {key}")
        result[key] = value
    return result


def _check(obj, path, texts, groups=()):
    if not isinstance(obj, dict):
        raise ValueError(f"{path} 应为 JSON 对象")
    diff = obj.keys() ^ set((*texts, *groups))
    if diff:
        raise ValueError(f"{path} 缺失或多余字段 {sorted(diff)}")
    for key in texts:
        if not isinstance(obj[key], str) or not obj[key].strip():
            raise ValueError(f"{path}.{key} 应为非空字符串")


def _placeholders(text, expected, path):
    try:
        fields = [(key, spec, conversion) for _, key, spec, conversion in Formatter().parse(text)
                  if key is not None]
    except ValueError as exc:
        raise ValueError(f"{path} 占位符格式错误") from exc
    if {k for k, _, _ in fields} != expected or any(s or c for _, s, c in fields):
        raise ValueError(f"{path} 需要的占位符为 {sorted(expected)}")


def parse_config(text):
    doc = json.loads(text, object_pairs_hook=_unique)
    _check(doc, "Task_prompt.json", (), ("scenario_count", "prompt", "participant"))
    if type(doc["scenario_count"]) is not int or doc["scenario_count"] < 1:
        raise ValueError("scenario_count 应为正整数")
    p, ui = doc["prompt"], doc["participant"]
    _check(p, "prompt", (*STAGES, *SUPPORT, "continue", "summary", "opening_request", "guidance",
                         "scene_number"), ("validation",))
    _check(p["validation"], "prompt.validation", ("instruction",), ("criteria",))
    _check(p["validation"]["criteria"], "prompt.validation.criteria", STAGES)
    _placeholders(p["scene_number"], {"scenario_number", "scenario_count"}, "prompt.scene_number")
    _check(ui, "participant", ("instruction", "next_scene"), ("fields", "feedback"))
    _placeholders(ui["instruction"], {"scenario_quantity"}, "participant.instruction")
    _check(ui["fields"], "participant.fields", STAGES)
    _check(ui["feedback"], "participant.feedback",
           ("revise", "incomplete", "repeated_question", "repeated_answer", "duplicate", "unavailable"))
    return doc


def parse_profiles(text):
    doc = json.loads(text, object_pairs_hook=_unique)
    _check(doc, "Personalization_prompt.json", (), ("profiles",))
    _check(doc["profiles"], "profiles", PROFILE_FIELDS)
    for name, fields in PROFILE_FIELDS.items():
        _placeholders(doc["profiles"][name], fields, "profiles." + name)
    return doc["profiles"]


def version_for(config, profiles=None):
    inputs = {"task": config, "profiles": PROFILES if profiles is None else profiles}
    snapshot = json.dumps(inputs, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "hypothetical-v9-" + hashlib.sha256(snapshot.encode()).hexdigest()[:12]


CONFIG = parse_config(CONFIG_PATH.read_text(encoding="utf-8-sig"))
SCENARIO_COUNT = CONFIG["scenario_count"]
PROMPT = CONFIG["prompt"]
PARTICIPANT = CONFIG["participant"]
PROFILES = parse_profiles(PROFILE_PATH.read_text(encoding="utf-8-sig"))
DIALOGUE_VERSION = version_for(CONFIG)
