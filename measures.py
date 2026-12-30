"""Questionnaire items and analysis coding for the OptBias experiment.

Chinese scale items follow resource/Scales.xlsx. Definitions, routing, and
score directions follow resource/Variable list.md. Raw responses are kept
separate from derived scores so that coding can be revisited.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from statistics import mean

from task_prompt import SCENARIO_COUNT, scenario_quantity


@dataclass(frozen=True)
class Item:
    key: str
    label: str
    choices: tuple[tuple[str, int | str], ...] = ()
    minimum: int | None = None
    maximum: int | None = None


@dataclass(frozen=True)
class Section:
    key: str
    title: str
    instruction: str
    items: tuple[Item, ...]


INSTRUMENT_VERSION = "likert7-v3"
LIKERT_POINTS = 7
DESCRIBE_7 = "1 表示完全不符合，7 表示非常符合。"
AGREE_7 = "1 表示非常不同意，7 表示非常同意。"
RISK_INSTRUCTION = "请分别拖动两条滑块，按自己的判断选择。0 表示完全不可能，100 表示相当确定。"


def rating_section(key, title, instruction, labels):
    choices = tuple((str(n), n) for n in range(1, LIKERT_POINTS + 1))
    items = tuple(
        Item(f"{key}_{n}", label, choices, 1, LIKERT_POINTS)
        for n, label in enumerate(labels, start=1)
    )
    return Section(key, title, instruction, items)


THREAT_AWARENESS = rating_section("threat_awareness", "对电信网络诈骗的看法", AGREE_7, (
    "我认为如今电信网络诈骗分子经常在网络上利用他人。",
    "我认为电信网络诈骗可能对个人的生活和财产造成严重后果。",
    "我认为电信网络诈骗相关信息可能对个体的情绪和行为产生负面影响。",
    "我认为电信网络诈骗可能对个人的学业、生活和财产安全造成严重不良后果。",
    "我认为在网络上粗心大意会使人更容易遭遇电信网络诈骗。",
    "我认为自己在网络环境中也存在遭遇电信网络诈骗的可能性。",
))

ANTI_FRAUD_SELF_EFFICACY = rating_section(
    "anti_fraud_self_efficacy", "对自己识别和应对诈骗的信心", AGREE_7, (
        "我有信心识别与电信网络诈骗相关的可疑信息。",
        "我有信心识别诈骗链接或诈骗网站。",
        "我有信心判断网络信息是否可信。",
        "我有信心保护自己的网络个人信息。",
        "在浏览互联网时，我有信心避免电信网络诈骗。",
        "在回复网络信息之前，我有信心进行核实。",
        "面对可能的电信网络诈骗情境，我有信心妥善处理。",
        "当遇到电信网络诈骗时，我有信心寻求帮助或举报。",
    ),
)

PRETEST = (
    THREAT_AWARENESS,
    ANTI_FRAUD_SELF_EFFICACY,
    rating_section("heuristic_processing", "日常决策", DESCRIBE_7, (
        "我做财务相关的决策之前通常会深思熟虑。",
        "做决定之前，我倾向于搜集一切必要的信息。",
        "做决定时，我会花时间仔细权衡利弊，分析风险与收益。",
        "如果我第一次从某人或某平台上买东西，我会仔细确认对方的可信度。",
        "在与陌生人打交道时，在证明对方可信之前最好保持谨慎。",
        "对于他人告诉我的事情，我会仔细核实。",
    )),
    rating_section("social_influence", "与他人相处", DESCRIBE_7, (
        "我很难拒绝他人。",
        "有人说我很容易被劝服。",
        "我经常担心会让他人失望。",
        "当有人对我的决定施加压力时，我通常会妥协。",
    )),
    rating_section("ai_usage", "日常使用 AI", AGREE_7, (
        "我可以在日常生活中操作AI应用。",
        "我可以使用AI应用来使我的日常生活更加轻松。",
        "我可以有目的地使用AI来实现我的日常目标。",
        "在日常生活中，我可以用一种使我的任务更轻松的方式与AI互动。",
        "在日常生活中，我可以通过与AI合作获得好处。",
        "我可以在日常生活中与AI进行有益的沟通。",
    )),
    rating_section("ai_knowledge", "对 AI 的了解", AGREE_7, (
        "我了解AI这一主题的最重要概念。",
        "我知道AI的定义。",
        "我可以评估使用AI的限制和机会。",
        "我可以评估使用AI所带来的优势和劣势。",
        "我可以思考AI的新用途。",
        "我可以想象AI可能的未来应用。",
    )),
)

RISK_ITEMS = (
    Item("self", "未来12个月内，你因电信网络诈骗遭受财物损失的可能性有多大？", minimum=0, maximum=100),
    Item("other", "未来12个月内，一位性别与你相同的Credamo用户因电信网络诈骗遭受财物损失的可能性有多大？", minimum=0, maximum=100),
)

def difficulty_label(count):
    return f"刚才要想出{scenario_quantity(count)}自己可能受骗的情境，你觉得有多容易或困难？"


POST_COMMON = (
    Section("difficulty", "情境构思", "1 表示非常容易，7 表示非常困难。", (
        Item("generation_difficulty", difficulty_label(SCENARIO_COUNT),
             tuple((str(n), n) for n in range(1, 8)), 1, 7),
    )),
)

POST_GUIDED = (
    rating_section("perceived_personalization", "对提问的感受", AGREE_7, (
        "我觉得模型是针对我个人的情况来提问的。",
        "模型提到的情境与我本人的情况相符。",
    )),
    rating_section("user_experience", "对话体验", AGREE_7, (
        "我对与AI的互动非常满意。",
        "我能够理解与AI的互动。",
        "AI帮助我更快地了解电信网络诈骗。",
        "与AI对话后，我对自己的电信网络诈骗认知程度更有信心了。",
        "如果可以，我愿意继续与AI对话。",
        # Local additions for recommendation and system rating in Variable list.md.
        # Chen et al. (2024), doi:10.1038/s41598-024-51969-w, uses 5-point agreement.
        "我愿意把这个AI对话系统推荐给他人。",
        "总体而言，我对这个AI对话系统的评价很好。",
    )),
)

CONTROLS = (
    Section("controls", "基本信息", "", (
        Item("age", "你的年龄（周岁）", minimum=1),
        Item("gender", "你的性别", (("男", "man"), ("女", "woman"), ("其他", "other"))),
        Item("education", "你的最高已完成学历", (
            ("小学及以下", "primary"), ("初中", "junior_secondary"),
            ("高中", "senior_secondary"), ("中专、职高或技校", "vocational_secondary"),
            ("大专", "associate"), ("大学本科", "bachelor"),
            ("硕士研究生", "master"), ("博士研究生", "doctorate"),
        )),
        Item("residence", "你目前居住的地区", (
            ("城市", "city"), ("城镇", "town"), ("农村", "rural"),
        )),
        Item("disposable_income", "你每月可支配收入约为多少元？", minimum=0),
    )),
)


def survey_pages(guided, scenario_count):
    post = POST_COMMON + (POST_GUIDED if guided else ())
    return ["consent", *(f"pre/{i}" for i in range(len(PRETEST + CONTROLS))),
            *(f"task/{i}" for i in range(scenario_count)), "risk",
            *(f"post/{i}" for i in range(len(post))), "complete"]


def validate_items(items: Iterable[Item], answers: Mapping) -> dict:
    """Select and normalize exactly the requested items, rejecting missing or invalid answers."""
    result = {}
    for item in items:
        value = answers.get(item.key)
        if value is None or value == "":
            raise ValueError(f"请完成「{item.label}」")
        if isinstance(value, bool):
            raise ValueError(f"请检查「{item.label}」的答案。")
        if item.choices:
            # Data submitted by numeric Gradio inputs can be integral floats.
            if isinstance(value, float) and value.is_integer():
                value = int(value)
            options = {str(code): code for _, code in item.choices}
            if str(value) not in options:
                raise ValueError(f"请从「{item.label}」的选项中选择。")
            value = options[str(value)]
        else:
            if isinstance(value, str) and value.strip().isdecimal():
                value = int(value.strip())
            if isinstance(value, float) and value.is_integer():
                value = int(value)
            if not isinstance(value, int):
                raise ValueError(f"请在「{item.label}」填写整数。")
            if item.minimum is not None and value < item.minimum:
                raise ValueError(f"「{item.label}」的最小值是 {item.minimum}。")
            if item.maximum is not None and value > item.maximum:
                raise ValueError(f"「{item.label}」的最大值是 {item.maximum}。")
        result[item.key] = value
    return result


def score_pretest(answers: Mapping) -> dict:
    scores = {}
    for section in PRETEST:
        ratings = validate_items(section.items, answers).values()
        if section.key == "heuristic_processing":
            ratings = [LIKERT_POINTS + 1 - rating for rating in ratings]
        scores[section.key] = mean(ratings)
    for section in (THREAT_AWARENESS, ANTI_FRAUD_SELF_EFFICACY):
        scores[f"{section.key}_level"] = "高" if scores[section.key] > (LIKERT_POINTS + 1) / 2 else "低"
    return scores


def score_outcomes(answers: Mapping) -> dict:
    ratings = validate_items(RISK_ITEMS, answers)
    return {"fraud_risk_optimism_bias": ratings["other"] - ratings["self"]}


def score_posttest(answers: Mapping, guided: bool) -> dict:
    scores = validate_items(POST_COMMON[0].items, answers)
    if guided:
        personalization, experience = POST_GUIDED
        scores[personalization.key] = mean(validate_items(personalization.items, answers).values())
        # Each experience item measures a different aspect. Retain item-level ratings.
        scores.update(validate_items(experience.items, answers))
    return scores


# Provisional low/medium/high coding; retain raw qualifications in the dataset.
EDUCATION_LEVEL = {
    "primary": 1, "junior_secondary": 1, "senior_secondary": 2, "vocational_secondary": 2,
    "associate": 3, "bachelor": 3, "master": 3, "doctorate": 3,
}


def code_controls(answers: Mapping) -> dict:
    raw = validate_items(CONTROLS[0].items, answers)
    return {
        "age": raw["age"],
        "gender_male": {"man": 1, "woman": 0}.get(raw["gender"]),
        "education_level": EDUCATION_LEVEL[raw["education"]],
    }
