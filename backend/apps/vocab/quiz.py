"""문제 출제.

정답 하나와 오답 셋을 골라 문제 하나를 만든다.

출제를 백엔드에서 하는 이유:
    - 오답을 프론트에서 뽑으려면 566개를 전부 받아야 한다.
    - 정답을 응답에 담아 보내면 사용자가 개발자도구로 미리 본다.
      채점은 별도 요청(grade)으로 받는다.
"""

from __future__ import annotations

import bisect
import functools
import hashlib
import hmac
import random
import re
import secrets
import string
from dataclasses import dataclass

from django.conf import settings
from django.core import signing
from django.db.models import Q, QuerySet
from django.db.models.functions import Trim

from .models import TERM_KEY, Sentence, Word
from .sampling import pick_pooled

# 정답이 무엇을 가리키는지. 채점한 뒤 무엇을 보여줄지 정하는 데 쓴다.
TARGET_WORD = "word"
TARGET_SENTENCE = "sentence"

# 보기 개수. 4지선다.
CHOICE_COUNT = 4

# 서명 용도 구분자. 다른 곳에서 만든 서명을 여기서 풀지 못하게 막는다.
# 값을 바꾸면 이미 발급된 토큰이 전부 무효가 된다(풀던 문제가 깨진다).
_SALT = "vocab.quiz.answer"

# 토큰 유효 시간(초). 한 문제를 푸는 데 30분이면 넉넉하다.
# 무제한으로 두면 어제 받은 토큰으로 오늘도 채점된다.
TOKEN_MAX_AGE = 30 * 60


def _fingerprint(answer_id: int, nonce: str) -> str:
    """정답 id 를 되돌릴 수 없는 값으로 바꾼다.

    문제마다 다른 nonce 를 섞기 때문에, 같은 단어라도 문제가 다르면
    지문이 달라진다. nonce 가 없으면 "정답이 42인 문제" 의 지문이 항상
    같아서, 한 번 알아낸 값을 계속 대조할 수 있다.
    """
    msg = f"{answer_id}:{nonce}".encode()
    return hmac.new(settings.SECRET_KEY.encode(), msg, hashlib.sha256).hexdigest()


def answer_payload(
    answer_id: int, choice_ids: list[int], answer_type: str = TARGET_WORD
) -> dict:
    """문제 하나의 채점 정보. 서명하기 전의 알맹이다.

    정답 id 를 그대로 담지 않는다. signing.dumps 는 위조를 막을 뿐
    내용을 숨기지 않아서, base64 로 풀면 값이 그대로 보인다.

    담는 것:
        a - 정답의 지문(HMAC). 되돌릴 수 없다
        n - 문제마다 다른 값. 같은 정답이라도 지문이 달라진다
        c - 보기 id 넷. 채점 후 정답을 찾는 데 쓴다

    보기 id 는 어차피 응답에 그대로 나가 있으므로 담아도 새는 정보가 없다.
    그 넷 중 무엇이 정답인지가 감춰지면 된다.

    서명과 분리해 둔 이유: 판(세션)은 이 알맹이를 자기 토큰 안에 넣어
    한 번만 서명한다. 토큰 안에 토큰을 넣으면 길이가 배로 늘어난다.
    """
    # random 이 아니라 secrets 를 쓴다. random 은 Mersenne Twister 라
    # 출력을 충분히 모으면 다음 값을 예측할 수 있다.
    nonce = secrets.token_urlsafe(16)
    return {
        "a": _fingerprint(answer_id, nonce),
        "n": nonce,
        # 정렬해서 담는다. 화면에 보이는 보기 순서와 토큰 안의 순서가
        # 같으면 "몇 번째에 담긴 것이 정답" 같은 단서가 생길 수 있다.
        "c": sorted(choice_ids),
        # 정답을 어느 표에서 찾을지. 빈칸 문제는 문장을 보여주지만 답은
        # 단어라, 이게 없으면 채점할 때 id 가 같은 엉뚱한 문장을 정답이라고
        # 띄운다. 판(세션) 토큰이 같은 값을 "tt" 로 담는 것과 같은 이유다.
        #
        # 키 이름이 "t" 가 아닌 이유: 판(세션)은 이 알맹이를 자기 상태에
        # 펼쳐 담는다(session.py 의 state["q"]). 거기에 이미 "t"(문제를 낸
        # 시각)가 있어서, "t" 로 두면 스프레드에서 한쪽이 에러 없이 덮인다.
        "at": answer_type,
    }


def sign_question(
    answer_id: int, choice_ids: list[int], answer_type: str = TARGET_WORD
) -> str:
    """채점 정보를 그 자체로 하나의 토큰으로 만든다.

    문제를 하나씩 내주는 옛 경로(vocab 의 quiz/grade)가 쓴다.
    """
    return signing.dumps(
        answer_payload(answer_id, choice_ids, answer_type), salt=_SALT
    )


def resolve_answer(payload: dict, picked_id: int) -> tuple[bool, int] | None:
    """(정답 여부, 정답 id). 알맹이가 망가졌으면 None.

    정답 id 는 보기 넷을 하나씩 대조해 찾는다. 지문에서 직접 꺼낼 수는
    없지만 후보가 넷뿐이라 금방 찾는다.
    """
    if not _valid_payload(payload):
        return None

    expected, nonce, choices = payload["a"], payload["n"], payload["c"]

    for cid in choices:
        # 타이밍 공격을 막는다. == 는 앞에서부터 비교해 다른 위치가 드러난다.
        if hmac.compare_digest(expected, _fingerprint(cid, nonce)):
            return cid == picked_id, cid

    # 알맹이는 정상인데 보기 중에 정답이 없다. 만들 수 없는 상태다.
    return None


def grade_answer(token: str, picked_id: int) -> tuple[bool, int, str] | None:
    """(정답 여부, 정답 id, 정답 종류) 를 돌려준다. 토큰이 위조·만료면 None.

    실패를 예외로 올리지 않는 이유: 사용자가 보내는 값이라 잘못된 토큰이
    정상 경로다. 여기서 터뜨리면 500 이 되고, 호출부는 400 으로 답해야 한다.

    한계: 토큰은 유효 시간 안에서 몇 번이든 다시 채점할 수 있고, 채점은
    맞든 틀리든 정답을 알려준다. 즉 한 번만 불러도 정답을 알 수 있다.
    이 경로는 점수를 저장하지 않아 속여봐야 본인 화면 숫자와 본인의
    오답 노트·복습·일일공부 출제 대상만 바뀐다.
    점수가 걸린 판은 apps.learning 의 세션을 쓴다 - 거기서는 문제를
    하나씩만 내주고, 판 토큰이 다음 문제로 넘어가면서 앞 문제는 닫힌다.
    """
    payload = _load(token)
    if payload is None:
        return None
    resolved = resolve_answer(payload, picked_id)
    if resolved is None:
        return None
    correct, answer_id = resolved

    # 종류가 없거나 모르는 값이면 채점하지 않는다.
    #
    # 단어로 간주하면 안 된다. 배포 직전 TOKEN_MAX_AGE 안에 발급된 문장
    # 토큰이 남아 있을 수 있고, 그것을 단어로 읽으면 상황 고르기를 풀던
    # 사람에게 엉뚱한 단어 해설이 뜬다(정답 id 가 Sentence pk 인데 같은
    # 번호의 Word 를 찾는다). 잘못 외우게 하느니 "새 문제를 받아주세요" 가
    # 낫고, 호출부가 그 문구로 400 을 낸다. 창이 지나면 이 분기는 다시 안
    # 걸린다.
    answer_type = payload.get("at")
    if answer_type not in (TARGET_WORD, TARGET_SENTENCE):
        return None
    return correct, answer_id, answer_type


def _valid_payload(payload: object) -> bool:
    """채점 정보의 모양을 본다.

    서명이 유효해도 모양까지 맞다는 보장은 없다. SECRET_KEY 를 가진
    쪽(우리 코드)이 잘못 만들었을 수도 있고, 옛 형식의 토큰이 남아
    있을 수도 있다. 여기서 안 걸러내면 대조하는 자리에서 터진다.
    """
    if not isinstance(payload, dict):
        return False
    if not isinstance(payload.get("a"), str):
        return False
    if not isinstance(payload.get("n"), str):
        return False
    choices = payload.get("c")
    if not isinstance(choices, list) or not choices:
        return False
    return all(isinstance(cid, int) and not isinstance(cid, bool) for cid in choices)


def _load(token: str) -> dict | None:
    try:
        payload = signing.loads(token, salt=_SALT, max_age=TOKEN_MAX_AGE)
    except (signing.BadSignature, signing.SignatureExpired):
        return None
    return payload if _valid_payload(payload) else None


class QuizKind:
    """문제 유형.

    화면에서 유형별로 묻는 말이 달라지므로 값을 프론트에도 내려준다.
    """

    MEANING = "meaning"  # 단어를 보여주고 뜻 고르기
    TERM = "term"  # 뜻을 보여주고 단어 고르기
    DESCRIPTION = "description"  # 설명을 보여주고 단어 고르기
    BLANK = "blank"  # 문장에서 용어를 가리고 맞히기
    SITUATION = "situation"  # 문장을 보여주고 나오는 상황 고르기

    WORD_KINDS = (MEANING, TERM, DESCRIPTION)
    SENTENCE_KINDS = (BLANK, SITUATION)
    ALL = WORD_KINDS + SENTENCE_KINDS

    LABELS = {
        MEANING: "뜻 고르기",
        TERM: "단어 고르기",
        DESCRIPTION: "설명 보고 맞히기",
        BLANK: "빈칸 채우기",
        SITUATION: "상황 고르기",
    }

    QUESTIONS = {
        MEANING: "이 단어의 뜻은?",
        TERM: "이 뜻에 해당하는 단어는?",
        DESCRIPTION: "이 설명에 해당하는 단어는?",
        BLANK: "빈칸에 들어갈 말은?",
        SITUATION: "이 말이 나오는 상황은?",
    }

    # 정답이 무엇을 가리키는지. 빈칸 문제는 문장을 보여주지만 답은 단어다.
    TARGETS = {
        MEANING: TARGET_WORD,
        TERM: TARGET_WORD,
        DESCRIPTION: TARGET_WORD,
        BLANK: TARGET_WORD,
        SITUATION: TARGET_SENTENCE,
    }


# 유형별 제한 시간(ms). 이 안에 맞히면 +1, 지나서 맞히면 0.
#
# 기준은 유형 이름이 아니라 읽을 것의 길이다. 지문이 단어 하나면 3초,
# 한 줄짜리 문장이면 7초. 설명 문제는 단어를 묻지만 지문이 문장이라
# 문장 쪽에 넣는다. 3초로 두면 지문을 다 읽기도 전에 시간이 끝난다.
TIME_LIMITS_MS = {
    QuizKind.MEANING: 3000,
    QuizKind.TERM: 3000,
    QuizKind.DESCRIPTION: 7000,
    QuizKind.BLANK: 7000,
    QuizKind.SITUATION: 7000,
}


@dataclass
class Choice:
    """보기 하나."""

    id: int
    text: str


@dataclass
class Question:
    """문제 하나."""

    kind: str
    kind_label: str
    question: str
    prompt: str
    choices: list[Choice]
    answer_id: int
    category: str
    category_label: str

    # 정답 id 가 무엇의 id 인지. 채점 뒤 무엇을 보여줄지 여기서 갈린다.
    # 빈칸 문제는 문장을 보여주지만 답은 단어라 word 다.
    answer_type: str = TARGET_WORD

    # 이 안에 맞히면 +1, 지나서 맞히면 0. 화면이 막대로 그린다.
    time_limit_ms: int = 3000

    # 빈칸 문제를 낸 문장. 같은 문장을 연달아 내지 않으려고 들고 있다.
    # 정답(단어)과 다른 값이라 exclude 에 섞어 쓸 수 없다.
    #
    # 검수 게이트의 입력이기도 하다. 일일공부는 낸 문제를 저장해 두고
    # 이어 풀 때 다시 주는데, 그때 보기와 이 문장이 아직 검수된 상태인지
    # 다시 거른다(daily_study._hidden_reason). 보기에 없는 콘텐츠로 지문을
    # 만드는 유형을 새로 만들면 이 칸을 채운다. 안 채우면 그 지문은 검수가
    # 취소돼도 걸리지 않는다.
    source_sentence_id: int | None = None

    # 지문 문장의 종류(SentenceKind: error·phrase). 문장이 지문인 문제(빈칸·
    # 상황)에만 채우고, 단어 문제는 빈 값이다. 화면이 에러 메시지만 고정폭
    # 으로 그리는 데 쓴다. 익히기 목록·상세와 같은 규칙이다
    # (devvoca-design SKILL: 단어·에러 메시지는 고정폭, 사람이 쓴 문장은 가변폭).
    sentence_kind: str = ""


def _pick_distractors(answer: Word, pool: QuerySet[Word], count: int) -> list[Word]:
    """오답 후보를 고른다.

    같은 분류에서 먼저 뽑는다. 아무 데서나 뽑으면 git 단어 문제에 DB 용어가
    섞여 답이 뻔해진다. 같은 분류가 모자라면 나머지로 채운다.

    무작위 고르기는 pick_pooled 다. 분류별 후보 번호를 기억해 두고 고른다. 정답처럼
    문제마다 다른 것은 queryset 에 걸지 않고 exclude 로 넘긴다(그래야 기억이 쓰인다).
    """
    picked = pick_pooled(
        pool.filter(category=answer.category), count, exclude=[answer.pk]
    )

    if len(picked) < count:
        # 분류가 작아서 모자란 경우. 이미 고른 것과 정답을 빼고 채운다.
        used = {answer.pk, *(w.pk for w in picked)}
        rest = pick_pooled(pool, count - len(picked), exclude=used)
        picked.extend(rest)

    return picked


def _mask_term(description: str, term: str) -> str:
    """설명 안에 들어 있는 단어를 가린다.

    설명 문제는 설명을 보고 단어를 맞히는 것인데, 설명이 "API 는 ..." 처럼
    시작하면 답이 지문에 그대로 있다. 566개 중 25개가 이렇다. 약어일수록
    설명에서 풀어 쓰다 보니 섞이기 쉽다.

    대소문자를 무시하는 이유: "REST" 를 설명에서 "Rest" 로 적은 경우가 있다.

    파생어까지 함께 가린다. "nit" 의 설명에 "nitpick 의 줄임말" 이 있으면
    단어만 정확히 맞춰서는 못 가린다. term 으로 시작하는 낱말은 전부
    지운다(nitpick, specification, RESTful, watchpoint).
    반대쪽(term 이 낱말 중간에 있는 forget, Rapid)은 답과 무관하므로
    건드리지 않는다.

    약어는 원형도 가린다. "API" 의 설명이 "Application Programming
    Interface 의 줄임말" 로 시작하면, 단어를 가려도 머리글자만 읽으면
    답이 나온다. 566개 중 112개가 이런 모양이다.

    여러 낱말로 된 단어는 낱말별로도 가린다. "pull request" 를 한 덩어리로
    가려도 "merge request 라고도 부른다" 가 남으면 답이 보인다.

    한글 발음 표기도 지운다. "CIDR" 의 설명 끝에 "'사이더' 로 읽는다"
    가 붙어 있으면 단어와 원형을 다 가려도 발음만 읽고 답을 고른다.
    566개 중 37개가 이 모양이다. 지우는 단위는 따옴표가 아니라 문장이다
    (이유는 _PRONUNCIATION 주석).

    해설은 가리지 않는다. 채점이 끝난 뒤에는 설명 원문을 그대로
    보여주므로 "무엇의 줄임말인가"·"어떻게 읽는가" 라는 학습 내용은
    그대로 남는다.
    """
    if not term:
        return description

    # 단어 경계를 봐야 한다. 그냥 찾아 바꾸면 "GET" 이 "forget" 안까지
    # 가려서 "for____" 가 되고, 가려진 자리 모양이 오히려 힌트가 된다.
    #
    # \b 대신 (?<!\w) 를 쓰는 이유: term 이 "C++" 나 ".NET" 처럼 기호로
    # 시작하면 \b 의 판정이 뒤집힌다.
    # re.escape 는 그런 기호를 정규식 메타문자로 해석하지 않게 막는다.
    #
    # 뒤쪽은 \w* 로 열어둔다. 낱말 시작이 term 과 같으면 나머지 글자까지
    # 함께 지워야 "____pick" 처럼 파생어 꼬리가 남지 않는다.
    pattern = rf"(?<!\w){re.escape(term)}\w*"
    masked = re.sub(pattern, "____", description, flags=re.IGNORECASE)

    # isupper() 로 보면 안 된다. 모든 글자가 대문자여야 참이라
    # IaaS, PaaS, SaaS, IoC, npm 처럼 소문자가 섞인 약어가 다 빠진다.
    # 대문자가 둘 이상이면 약어로 본다.
    if " " not in term and sum(c.isupper() for c in term) >= 2:
        masked = _mask_expansion(masked, term)

    # 네 글자 이상만 보는 이유: "big O" 의 "big" 처럼 짧은 낱말은 설명
    # 어디에나 나와서, 가리면 문장을 읽을 수 없게 된다.
    if " " in term:
        for word in term.split():
            if len(word) >= 4:
                masked = re.sub(
                    rf"(?<!\w){re.escape(word)}\w*",
                    "____",
                    masked,
                    flags=re.IGNORECASE,
                )

    # 발음은 약어가 아닌 단어에도 적혀 있어 종류를 가리지 않고 지운다.
    masked = _PRONUNCIATION.sub("", masked).strip()

    return masked


# 대문자로 시작하는 낱말이 둘 이상 이어진 덩어리. 약어의 원형은 대개
# 이 모양이다("Application Programming Interface"). "Role-Based Access
# Control" 처럼 하이픈으로 이어지기도 한다.
#
# 중간 낱말의 첫 글자를 소문자까지 허용하는 이유: "Proof of Concept"
# 처럼 연결어가 소문자인 원형이 있다. 시작과 끝은 대문자로 묶어
# 평범한 영어 문장 전체가 걸리는 것을 막는다.
#
# 쉼표도 구분자로 본다: "Create, Read, Update, Delete" 처럼 나열로
# 적은 원형이 있다.
_SEP = r"(?:[ -]|,\s*)"
# 낱말 안에는 아포스트로피가 올 수 있다. "Don't Repeat Yourself"(DRY) 처럼
# 축약형이 들어간 원형이 있어, 여기서 끊기면 머리글자가 어긋난다.
_LETTERS = r"[A-Za-z]['’A-Za-z]*"
_EXPANSION = re.compile(
    rf"[A-Z]['’A-Za-z]*(?:{_SEP}{_LETTERS})*{_SEP}[A-Z]['’A-Za-z]*"
)

# 한글 발음 표기가 들어간 문장. "'사이더' 로 읽는다." 처럼 적는다.
#
# 문장 전체를 잡는 이유: 따옴표 안만 지우면 꼬리가 남아 그대로 샌다.
# K8s 의 설명이 "'케이츠' 로 읽거나 그냥 쿠버네티스라고 읽는다" 인데,
# 따옴표만 가리면 "쿠버네티스라고" 가 남아 답이 그대로 보인다.
#
# 앞은 문장 부호나 글 시작까지, 뒤는 마침표까지 본다. 한 설명에 발음이
# 두 번 나오는 것이 있어(ACID 는 "'에이시아이디' 가 아니라 '애시드' 로
# 읽는다", a11y 는 "또는" 으로 둘) 문장 단위로 끊어야 둘 다 걸린다.
#
# "읽" 만 보면 안 된다. `발음은 '스키마'다` 처럼 읽는다는 말 없이
# 적은 것이 셋 있다(schema·null·verbose). schema 는 지문 끝이
# "발음은 '스키마'다." 라서 보기에 schema 가 있으면 바로 골라진다.
#
# 마침표를 필수로 두지 않는다. 지금 시드는 전부 마침표로 끝나지만,
# AI 파이프라인이 넣는 설명에는 강제가 없어 마지막 문장이 마침표 없이
# 끝나면 그 문장이 안 지워진다.
#
# 표시말이 따옴표 앞에 오기도 한다("발음은 '스키마'다"). 순서를 고정하면
# 그쪽을 놓치므로, 한 문장 안에 따옴표와 표시말이 둘 다 있는지만 본다.
_PRONUNCIATION = re.compile(
    r"(?:(?<=\.)|(?<=^))"
    r"(?=[^.]*['’][가-힣]+['’])(?=[^.]*(?:읽|발음))"
    r"[^.]*(?:\.|$)"
)


def _mask_expansion(description: str, term: str) -> str:
    """약어의 원형을 가린다. 머리글자가 약어와 같은 덩어리만 지운다.

    "SQL" 의 설명에 "Structured Query Language" 가 있으면 가리고,
    "Git Bash" 처럼 머리글자가 다른 덩어리는 그대로 둔다.

    머리글자를 두 가지로 세는 이유: 약어가 연결어를 빼고 만들어지는 경우가
    있다. "Redundant Array of Independent Disks" 는 of 를 빼야 RAID 가 되고,
    "Proof of Concept" 는 of 를 넣어야 POC 가 된다. 둘 중 하나라도 맞으면
    원형으로 본다.
    """

    def replace(match: re.Match) -> str:
        # 정규식이 "쉼표 뒤 임의 공백" 을 구분자로 보므로 여기서도 같아야
        # 한다. \s 를 빼면 줄바꿈이 낱말 앞에 붙어 머리글자가 어긋나고,
        # 에러 없이 마스킹이 빠진다.
        words = [w for w in re.split(r"[\s,-]+", match.group()) if w]
        all_initials = "".join(w[0] for w in words)
        # 소문자로 시작하는 낱말(of, and, the ...)을 뺀 머리글자
        major_initials = "".join(w[0] for w in words if w[0].isupper())

        target = term.upper()
        if all_initials.upper() == target or major_initials.upper() == target:
            return "____"
        return match.group()

    return _EXPANSION.sub(replace, description)


def _build(kind: str, answer: Word, distractors: list[Word]) -> Question:
    """유형에 맞춰 지문과 보기를 만든다."""
    if kind == QuizKind.MEANING:
        prompt = answer.term
        options = [Choice(w.pk, w.meaning) for w in [answer, *distractors]]
    elif kind == QuizKind.TERM:
        prompt = answer.meaning
        options = [Choice(w.pk, w.term) for w in [answer, *distractors]]
    else:
        prompt = _mask_term(answer.description, answer.term)
        options = [Choice(w.pk, w.term) for w in [answer, *distractors]]

    random.shuffle(options)

    return Question(
        kind=kind,
        kind_label=QuizKind.LABELS[kind],
        question=QuizKind.QUESTIONS[kind],
        prompt=prompt,
        choices=options,
        answer_id=answer.pk,
        category=answer.category,
        category_label=answer.get_category_display(),
        answer_type=QuizKind.TARGETS[kind],
        time_limit_ms=TIME_LIMITS_MS[kind],
    )


def make_question(
    pool: QuerySet[Word],
    kind: str | None = None,
    exclude_ids: list[int] | None = None,
    choices_from: QuerySet[Word] | None = None,
) -> Question | None:
    """문제 하나를 만든다. 만들 수 없으면 None.

    kind 를 주지 않으면 매번 무작위로 고른다 - 같은 유형이 이어지면
    답을 외우지 않고 패턴을 외우게 된다.

    exclude_ids 는 방금 낸 문제를 다시 내지 않기 위한 것이다. 정답에만
    적용한다. 오답 보기까지 빼면 최근 푼 만큼 보기 후보가 줄어드는데,
    같은 단어가 오답으로 다시 나오는 건 문제가 되지 않는다.

    choices_from 을 주면 오답 보기를 거기서 뽑고, 안 주면 pool 에서 뽑는다.
    정답 범위를 좁혀 낼 때 필요하다. 좁힌 것 몇 개끼리만 보기를 채우면
    넷이 전부 방금 본 단어라 소거법으로 풀리고, 범위가 보기 수(4)보다
    작으면 문제를 만들 수 없다.
    """
    # WORD_KINDS 로 좁힌다. 이 함수는 단어만 만들 수 있는데, ALL 에는
    # 문장 유형(blank/situation)도 들어 있다. 그대로 두면 지문은 단어
    # 설명인데 묻는 말은 "이 말이 나오는 상황은?" 이 되고, 정답 종류가
    # sentence 로 붙어 나중에 엉뚱한 문장을 정답이라고 보여준다.
    kind = kind if kind in QuizKind.WORD_KINDS else random.choice(QuizKind.WORD_KINDS)

    candidates = pool

    # 설명 문제는 설명이 있는 단어만 낼 수 있다.
    if kind == QuizKind.DESCRIPTION:
        candidates = candidates.exclude(description="")

    chosen = pick_pooled(candidates, 1, exclude=exclude_ids or ())
    if not chosen:
        return None
    answer = chosen[0]

    return _with_answer(kind, answer, choices_from if choices_from is not None else pool)


def make_for_word(answer: Word, pool: QuerySet[Word], kind: str | None = None) -> Question | None:
    """이 단어를 정답으로 하는 문제. 만들 수 없으면 None.

    복습과 문제풀기의 ?item= 이 쓴다. 둘 다 무엇을 낼지 이미 정해져
    있다. 복습에서 무작위로 고르면 복습이 아니라 그냥 문제풀이가 되고,
    상세에서 "이 단어로 문제 풀기" 를 눌렀는데 다른 단어가 나오면 안 된다.

    설명 문제는 설명이 있어야 낼 수 있으므로, 지정한 유형을 못 내면 낼
    수 있는 다른 유형으로 바꾼다. 여기서 None 을 내면 그 단어는 복습에
    다시 나오지 않는다.
    """
    kind = kind if kind in QuizKind.WORD_KINDS else random.choice(QuizKind.WORD_KINDS)

    if kind == QuizKind.DESCRIPTION and not answer.description:
        others = [one for one in QuizKind.WORD_KINDS if one != QuizKind.DESCRIPTION]
        kind = random.choice(others) if others else kind

    return _with_answer(kind, answer, pool)


def _with_answer(kind: str, answer: Word, pool: QuerySet[Word]) -> Question | None:
    """정답이 정해진 뒤의 공통 부분 - 보기를 채워 문제를 만든다."""
    distractors = _pick_distractors(answer, pool, CHOICE_COUNT - 1)
    if len(distractors) < CHOICE_COUNT - 1:
        # 보기를 채울 만큼 단어가 없다. 문제를 못 만든다.
        return None

    return _build(kind, answer, distractors)


# 빈칸 자리에 넣는 표시. 화면이 이 문자열을 찾아 칸으로 그린다.
BLANK_MARK = "____"

# 빈칸을 뚫고도 읽을 말이 남았는지 볼 때 쓴다.
_HAS_LETTER = re.compile(r"[A-Za-z]")


# 문장에서 용어를 찾을 때 쓰는 경계. 앞뒤가 알파벳이면 다른 단어의 일부다.
# "for" 가 "format" 안에서 잡히면 엉뚱한 자리에 빈칸이 뚫린다.
#
# 이제는 DB 가 먼저 좁힌 몇 개(_terms_for)에만 쓴다. 예전에는 문장마다 단어
# 전부에 불러서 캐시(2048개)를 넘는 순간 매번 다시 컴파일했고, 단어 2,100개에서
# 빈칸 문제 하나가 0.3초, 1만 개에서 1.3초, 100만 개에서 2분이 걸렸다(11-12 측정).
@functools.lru_cache(maxsize=2048)
def _term_pattern(term: str) -> re.Pattern[str]:
    return re.compile(
        rf"(?<![A-Za-z]){re.escape(term)}(?![A-Za-z])", re.IGNORECASE
    )


# 빈칸을 뚫을 때 쓰는 패턴. 찾기용(_term_pattern)과 달리 뒤에 붙은 글자까지
# 함께 지운다. 낱말이 정확히 같은 자리만 지우면 파생어가 답을 그대로 보여준다.
# 시드 380개 중 5개가 이렇다:
#   "IndexError: list ____ out of range"        (정답 index)
#   "RecursionError: maximum ____ depth ..."    (정답 recursion)
#   "____.decoder.JSONDecodeError: ..."         (정답 JSON)
# 설명 문제 쪽 _mask_term 이 이미 같은 이유로 \w* 를 쓰고 있다.
#
# 앞쪽은 열지 않는다. "for" 가 "format" 안에서 잡히면 엉뚱한 자리가 뚫린다.
@functools.lru_cache(maxsize=2048)
def _blank_pattern(term: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![A-Za-z]){re.escape(term)}\w*", re.IGNORECASE)


def _blank_out(text: str, term: str) -> str | None:
    """문장에서 용어가 나오는 자리를 모두 빈칸으로 바꾼다.

    못 찾거나, 다 지우고 나면 읽을 말이 안 남으면 None.
    호출부가 다른 문장으로 넘어간다.

    처음 하나만 바꾸지 않는 이유: 같은 용어가 두 번 나오는 문장에서 한쪽만
    지우면 남은 쪽이 정답을 그대로 보여준다. 시드 문장 12개가 이렇다.
    예: "____ prematurely closed connection ... from upstream"
    """
    replaced, count = _blank_pattern(term).subn(BLANK_MARK, text)
    if not count:
        return None

    # 문장이 용어 하나로만 이뤄져 있으면 단서가 없다. 예: 문장이 "upstream"
    if not _HAS_LETTER.search(replaced.replace(BLANK_MARK, " ")):
        return None

    return replaced


# 에러 메시지 머리에 오는 등급 말. 서로 바꿔 넣어도 메시지가 말이 된다.
# "____: cannot find symbol" 에 error 와 fatal 이 같이 보기로 나오면 둘 다
# 맞는 답이라, 정답이 이 중 하나면 나머지는 빈칸 보기에서 뺀다. 모두 debug
# 분류라 같은 분류에서 먼저 뽑는 _pick_distractors 가 자주 함께 고른다.
_LEVEL_WORDS = re.compile(r"^(error|warning|fatal|panic|exception)$", re.IGNORECASE)


def _terms_in(text: str, terms: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """문장 안에 실제로 들어 있는 단어들. 받은 단어를 정규식으로 하나씩 본다.

    단어 전부를 넘기면 단어 수만큼 느려진다. 빈칸 문제는 _terms_for 로 먼저
    좁힌 것만 넘긴다.
    """
    return [(pk, term) for pk, term in terms if _term_pattern(term).search(text)]


_ASCII_LETTERS = frozenset(string.ascii_letters)

# 용어가 될 수 있는 조각의 최대 길이. Word.term 이 이보다 길 수 없다.
_TERM_MAX_LENGTH = Word._meta.get_field("term").max_length

# 한 번에 DB 에 묻는 후보 조각 수의 상한(한 묶음, _BLANK_BATCH 문장의 합). 더하면 넘치는 문장은
# 이번 문제에서 빼고 다음 문장을 본다. 혼자 넘치는 문장은 빈칸 후보가 아니다.
# SQLite 의 변수 수 상한(32,766)보다 아래로 둔다. Postgres 는 상한이 없지만
# 숫자·기호가 많은 긴 로그(UUID 여럿, 16진수 스택 트레이스)는 수십만 개가 되어
# 쿼리 하나에 수십 MB 가 실린다. 시드 문장 하나는 중앙값 67개, 최대 888개다.
# ponytail: 넘치면 뺀다. 그런 문장도 빈칸으로 내야 하면 문장 하나의 IN 도 나눠 묻는다.
_MAX_CANDIDATES = 20000

# 빈칸 문제를 만들 때 한 쿼리로 대 보는 문장 수(make_blank_question).
_BLANK_BATCH = 4

# 후보를 만들어 볼 문장의 최대 길이. 길면 빈칸 후보에서 뺀다. 같은 글자가 길게
# 이어지면(구분선 "-----", "0000") 후보 수는 적은데 만드는 데 길이 x 100 번이
# 들어, 20만 자에 2초가 걸렸다. 화면에도 3천 자 넘는 지문은 못 보인다.
_MAX_TEXT_LENGTH = 3000


def _is_term_edge(ch: str) -> bool:
    """용어의 첫 글자나 끝 글자가 될 수 있나. 공백이 아닌 ASCII 글자.

    Word.term 은 영어 용어라 ASCII 로 시작하고 끝난다. 이 조건이 없으면 한글이
    든 문장에서는 한글 글자마다 경계가 되어(알파벳이 아니므로) 후보가 글자 수
    x 100 개로 불어난다. 한글이 섞인 95자 문장이 2천 개를 넘었다.
    """
    return ch < "\x80" and not ch.isspace()


def _term_candidates(text: str) -> set[str] | None:
    """문장에서 용어가 될 수 있는 조각을 모두 소문자로 모은다. 너무 많으면 None.

    _term_pattern 과 같은 경계를 쓴다. 조각 바로 앞과 바로 뒤가 영어 알파벳이
    아니면 후보다. 그래서 "format" 에서 "for" 는 후보가 아니고, "CI/CD" 에서는
    "CI", "CD", "CI/CD" 가 모두 후보다. 여러 낱말 용어("out of scope")도 같은
    방식으로 잡힌다. 조각의 첫 글자와 끝 글자는 공백이 아닌 ASCII 다
    (_is_term_edge). 그래서 한글·일본어로 시작하거나 끝나는 term 은 못 찾는다.

    후보 수는 문장으로 정해지고 단어 수와는 상관이 없다. 시드 문장 하나에
    중앙값 67개, 최대 888개다.
    """
    n = len(text)
    if n > _MAX_TEXT_LENGTH:
        return None
    starts = [
        i
        for i in range(n)
        if _is_term_edge(text[i]) and (i == 0 or text[i - 1] not in _ASCII_LETTERS)
    ]
    ends = [
        j
        for j in range(1, n + 1)
        if _is_term_edge(text[j - 1]) and (j == n or text[j] not in _ASCII_LETTERS)
    ]
    found: set[str] = set()
    for i in starts:
        # ends 는 오름차순이라, 100자를 넘는 순간 그 시작점은 끝낸다.
        k = bisect.bisect_right(ends, i)
        while k < len(ends) and ends[k] - i <= _TERM_MAX_LENGTH:
            found.add(text[i : ends[k]].lower())
            k += 1
        if len(found) > _MAX_CANDIDATES:
            return None
    return found


def _terms_for(words: QuerySet[Word], candidates: set[str]) -> list[tuple[int, str, str]]:
    """후보 조각과 같은 단어를 DB 에서 한 번에 찾는다. (id, term, 소문자 term).

    방향을 뒤집은 것이다. 예전에는 단어 전부를 읽어 문장마다 대 봤다. 지금은
    문장에서 나올 수 있는 조각을 만들어 "이 조각과 같은 단어" 를 묻는다. 단어가
    100만 개여도 쿼리 한 번이다. 대소문자는 무시하고(정규식의 IGNORECASE),
    앞뒤 띄어쓰기를 뗀다. SQL TRIM 은 띄어쓰기(U+0020)만 떼서 예전 t.strip()
    과 달리 탭·줄바꿈은 남지만, 단어를 넣는 길(Admin 폼, AI 파이프라인, 시드)이
    모두 strip 한다.

    식은 Word 의 인덱스와 같은 TERM_KEY 를 쓴다. 식이 다르면 결과는 같은데
    Postgres 가 인덱스를 못 써서 단어 표 전체를 훑는다.

    순서는 words 의 정렬(term)을 따른다. 같은 길이 후보 중 무엇을 고를지가
    예전과 같아진다.
    """
    if not candidates:
        return []
    return [
        (pk, term.strip(), key)
        for pk, term, key in words.annotate(_term_key=TERM_KEY)
        .filter(_term_key__in=candidates)
        .values_list("pk", "term", "_term_key")
    ]


def make_blank_question(
    sentences: QuerySet[Sentence],
    words: QuerySet[Word],
    exclude_sentence_ids: list[int] | None = None,
) -> Question | None:
    """문장에서 용어 하나를 가리고 맞히는 문제.

    만들 수 없으면 None - 호출부가 다른 유형으로 넘어간다. 단어가 안 들어
    있는 문장이 절반쯤(2026-08 기준 380개 중 162개) 되기 때문에 실패가
    예외가 아니라 정상 흐름이다.
    """
    # 몇 개만 뽑아 그중 되는 것을 쓴다. 전부 훑으면 매 요청마다 380개를
    # 스캔하게 되고, 안 되는 문장이 절반이라 몇 번만 시도해도 충분히 걸린다.
    picked = pick_pooled(sentences, 12, exclude=exclude_sentence_ids or ())
    if not picked:
        return None

    # 뽑은 문장을 _BLANK_BATCH 개씩 나눠 그 후보 조각으로 묻는다. 문장마다 물으면 실패가
    # 이어질 때 쿼리가 12번이 되고, 12개를 한 번에 물으면 조각이 1,000개가 넘어 SQL 을
    # 짜는 데 CPU 를 쓴다(12-21 점검에서 빈칸 문제 하나를 만드는 CPU 가 단어 문제의 3배쯤).
    # 단어가 든 문장이 절반쯤이라 첫 묶음에서 대개 끝난다. 상한을 넘기는 문장은 빼고 다음
    # 문장을 본다(_MAX_CANDIDATES).
    for start in range(0, len(picked), _BLANK_BATCH):
        made = _blank_from(picked[start : start + _BLANK_BATCH], words)
        if made is not None:
            return made
    return None


def _blank_from(batch: list[Sentence], words: QuerySet[Word]) -> Question | None:
    """make_blank_question 의 한 묶음. 이 문장들로 못 만들면 None."""
    usable: list[tuple[Sentence, set[str]]] = []
    asking: set[str] = set()
    for sentence in batch:
        mine = _term_candidates(sentence.text)
        if mine is None or len(asking | mine) > _MAX_CANDIDATES:
            continue
        usable.append((sentence, mine))
        asking |= mine
    terms = _terms_for(words, asking)
    if not terms:
        return None

    for sentence, mine in usable:
        # 영어 알파벳 안에서는 후보와 DB 가 이미 정규식과 같은 판정을 한다.
        # 정규식으로 한 번 더 보는 것은 대소문자 접기가 파이썬 정규식과 다른
        # 글자(비ASCII) 때문이다. 판정을 예전과 똑같이 두려는 것이다.
        found = _terms_in(
            sentence.text, [(pk, term) for pk, term, key in terms if key in mine]
        )
        if not found:
            continue

        # 여러 개면 가장 긴 것을 고른다. "out of scope" 와 "scope" 가 같이
        # 잡히면 긴 쪽이 더 배울 것이 많고, 짧은 쪽은 긴 것 안에 들어 있어
        # 빈칸을 뚫으면 남은 조각이 단서가 된다.
        answer_id, term = max(found, key=lambda pair: len(pair[1]))

        prompt = _blank_out(sentence.text, term)
        if prompt is None:
            continue

        answer = words.filter(pk=answer_id).first()
        if answer is None:
            continue

        choice_pool = words
        if _LEVEL_WORDS.match(term):
            choice_pool = words.exclude(term__iregex=_LEVEL_WORDS.pattern)

        # 등급 말이 정답이면 후보가 줄어 이 문장만 모자랄 수 있다. 다른 문장으로 넘어간다.
        distractors = _pick_distractors(answer, choice_pool, CHOICE_COUNT - 1)
        if len(distractors) < CHOICE_COUNT - 1:
            continue

        options = [Choice(w.pk, w.term) for w in [answer, *distractors]]
        random.shuffle(options)

        return Question(
            kind=QuizKind.BLANK,
            kind_label=QuizKind.LABELS[QuizKind.BLANK],
            question=QuizKind.QUESTIONS[QuizKind.BLANK],
            prompt=prompt,
            choices=options,
            answer_id=answer.pk,
            category=answer.category,
            category_label=answer.get_category_display(),
            answer_type=QuizKind.TARGETS[QuizKind.BLANK],
            time_limit_ms=TIME_LIMITS_MS[QuizKind.BLANK],
            source_sentence_id=sentence.pk,
            sentence_kind=sentence.kind,
        )

    return None


# context 가 "어디서 보이는가" 를 가리키는 값인지 본다.
#
# 이 칸에는 성격이 다른 둘이 섞여 있다(seed_sentences.py 의 주석이 그렇게
# 정의한다). "회의가 길어질 때" 는 장면이고 "운영체제 교재" 는 자리다.
#
# 섞어서 한 문제에 내면 안 되는 이유: "이 말이 나오는 상황은?" 에 보기가
# [응답을 파싱할 때 / 데이터베이스 교재 / npm install 실행 시 / 위험한
# 변경을 논의할 때] 로 나오면, 혼자 종류가 다른 것이 눈에 띄어 답이 아닌
# 것부터 지워진다. 4지선다가 사실상 3지선다가 된다.
#
# 자리 쪽을 버리지 않는 이유: "이 에러 어디서 봤더라" 는 실제로 쓸모 있는
# 물음이다. 버리는 대신 같은 종류끼리 모아 묻는 말을 바꿔 낸다.
#
# 가르는 기준은 낱말이 아니라 어미다. "화면·응답·문서" 같은 낱말로 가르면
# "화면이 덜컹거릴 때"·"응답을 JSON 으로 파싱할 때" 처럼 장면인데 자리로
# 걸리는 것이 17개 나온다. 그 값들이 자리형 문제에 정답으로 섞이면, 보기
# 셋만 진짜 자리라서 혼자 튀는 정답이 그대로 드러난다.
#
# "~때/경우/중/뒤/전" 으로 끝나면 무슨 낱말이 들어 있든 장면이다. 이걸
# 먼저 보고, 그다음에 자리 낱말을 본다. 이 기준으로 417개가 자리 94 /
# 장면 323 으로 갈린다.
#
# 낱말 목록은 여기 한 곳에 두고, 파이썬 정규식과 쿼리 조건을 둘 다 여기서
# 만든다. 따로 적으면 한쪽만 고쳐져 둘의 판정이 갈린다(_place_filter 참고).
_SCENE_ENDINGS = ("때", "경우", "중", "뒤", "전", "후", "면")
_PLACE_WORDS = (
    "교재", "로그", "문서", "메시지", "화면", "출력", "콘솔",
    "리포트", "본문", "응답", "Events", "Description",
)
_SCENE_END = re.compile(f"({'|'.join(map(re.escape, _SCENE_ENDINGS))})$")
_PLACE_WORD = re.compile(f"({'|'.join(map(re.escape, _PLACE_WORDS))})")

def _place_filter(pool: QuerySet[Sentence], want_place: bool) -> QuerySet[Sentence]:
    """`_is_place` 와 같은 기준으로 거른 queryset.

    파이썬과 DB 가 같은 답을 내야 한다. 정답의 종류는 파이썬이
    판정하고 보기는 DB 가 고르는데, 둘이 갈리면 정답이 자기가 걸러진 쪽
    풀에서 뽑혀 보기가 다시 섞인다.

    그래서 어미는 끝 공백을 뗀 값(`Trim`)에 묻는다. 다만 Postgres 의
    TRIM 은 스페이스만 지우고 파이썬 strip() 은 줄바꿈·탭까지 지운다.
    끝에 줄바꿈이나 탭이 붙은 값은 둘이 갈릴 수 있다. 2026-11-13 에 측정
    DB 의 문장 5,366개에서 그런 값은 0개였다.

    정규식(`~`)이 아니라 LIKE(`contains`·`endswith`)로 묻는다. 문장이
    5,366개일 때 Postgres 가 한글 정규식을 모든 문장에 대느라 이 쿼리
    하나에 42ms 가 걸렸다(2026-11-13 측정). 낱말을 그대로 찾는 일이라
    LIKE 로 같은 답이 나온다. 두 쪽 다 대소문자를 가린다(Postgres 기준.
    SQLite 의 contains 는 가리지 않는다).

    "어미가 장면이 아니면서 자리 낱말을 가진 것" 은 두 조건을 & 와 ~ 로
    겹쳐 표현한다. 낱말이 들어 있는지는 끝 공백과 상관없어 다듬지 않은
    칸에 묻는다. 다듬은 값에 물으면 Postgres 가 조건마다 TRIM 을 다시 해
    그것만으로 5ms 가 더 든다.
    """
    trimmed = pool.annotate(_ctx=Trim("context"))
    has_word = Q()
    for word in _PLACE_WORDS:
        has_word |= Q(context__contains=word)
    scene_end = Q()
    for end in _SCENE_ENDINGS:
        scene_end |= Q(_ctx__endswith=end)
    is_place = has_word & ~scene_end
    return trimmed.filter(is_place) if want_place else trimmed.exclude(is_place)


def _is_place(context: str) -> bool:
    """이 값이 장면이 아니라 자리를 가리키면 참.

    어미를 먼저 본다 - "~때" 로 끝나면 "화면" 이 들어 있어도 장면이다.

    끝 공백을 떼고 본다. 쿼리 쪽(`_place_filter`)과 다른 점(끝 줄바꿈·탭)은
    그 독스트링 참고.
    """
    context = context.strip()
    if _SCENE_END.search(context):
        return False
    return bool(_PLACE_WORD.search(context))


def make_situation_question(
    sentences: QuerySet[Sentence],
    exclude_ids: list[int] | None = None,
    answer: Sentence | None = None,
) -> Question | None:
    """문장을 보여주고 그 말이 나오는 상황(또는 자리)을 고르는 문제.

    answer 를 주면 그 문장을 정답으로 한다 - 복습이 그렇게 쓴다. 상황이
    비어 있으면 이 유형을 못 내므로 None 이다.

    보기 넷은 같은 종류로만 모은다. 장면과 자리가 섞이면 답이 아닌
    것이 먼저 지워진다(_SCENE_END 주석 참고). 종류에
    따라 묻는 말도 바꿔서, 보기가 전부 자리면 "이 말은 어디서 보이나?"
    로 묻는다.
    """
    pool = sentences.exclude(context="")

    if answer is not None:
        if not answer.context:
            return None
    else:
        chosen = pick_pooled(pool, 1, exclude=exclude_ids or ())
        if not chosen:
            return None
        answer = chosen[0]

    # 정답과 같은 종류(장면이면 장면, 자리면 자리)만 보기로 쓴다.
    want_place = _is_place(answer.context)

    # 같은 상황 글자를 쓰는 문장이 있다(2026-08 기준 380개 중 149개가
    # 남과 상황을 공유하고, 한 상황에 최대 14개). 정답과 겹치는 것만
    # 빼면 오답끼리 겹치는 것이 남아 보기 둘이 똑같아 보인다.
    # 그러면 4지선다가 사실상 2지선다가 되어 찍기 확률이 두 배가 된다.
    #
    # 쿼리로는 "서로 다른 상황 셋" 을 뽑을 수 없어(DISTINCT ON 은 정렬을
    # 고정해야 해서 무작위와 섞이지 않는다) 넉넉히 받아 파이썬에서 고른다.
    #
    # 종류를 파이썬이 아니라 쿼리에서 거르는 이유: 자리형이 전체의 1/4 이
    # 안 돼서, 섞인 채로 15개를 받아 거르면 셋을 못 채우는 일이 자리형
    # 문제의 22% 정도 생긴다. 그러면 이 유형이 None 을 내고 다른 유형으로
    # 떨어진다.
    #
    same_kind = _place_filter(pool, want_place)

    def pick(candidates) -> list[Sentence]:
        chosen: list[Sentence] = []
        seen = {answer.context}
        for one in pick_pooled(
            candidates, (CHOICE_COUNT - 1) * 5, exclude=[answer.pk]
        ):
            if one.context in seen:
                continue
            seen.add(one.context)
            chosen.append(one)
            if len(chosen) == CHOICE_COUNT - 1:
                break
        return chosen

    distractors = pick(same_kind)

    # 같은 종류로 넷을 못 채우면 섞어서라도 낸다.
    #
    # None 을 내지 않는다. 복습은 틀린 항목을 정답으로 지정해 부르는데
    # (review.py), 여기서 None 을 내면 그 문장은 복습에 다시 나오지 않는다.
    # 보기가 섞여도 문제는 풀 수 있지만, 안 나오면 틀린 것을 다시 볼 길이
    # 없다.
    #
    # 지금 시드에서도 이 분기를 탄다. 문제풀기는 분류로 좁힌 pool 을
    # 넘기는데(views.py), debug 분류는 서로 다른 자리가 셋뿐이라 자리
    # 문제를 못 만든다. cs·git·review 처럼 한쪽이 0인 분류도 있다.
    # 전체 pool 로만 보면 넉넉해 보여서 놓치기 쉽다.
    if len(distractors) < CHOICE_COUNT - 1:
        distractors = pick(pool)
        want_place = False

    if len(distractors) < CHOICE_COUNT - 1:
        return None

    options = [Choice(s.pk, s.context) for s in [answer, *distractors]]
    random.shuffle(options)

    return Question(
        kind=QuizKind.SITUATION,
        kind_label="자리 고르기" if want_place else QuizKind.LABELS[QuizKind.SITUATION],
        question=(
            "이 말은 어디서 보이나?"
            if want_place
            else QuizKind.QUESTIONS[QuizKind.SITUATION]
        ),
        prompt=answer.text,
        choices=options,
        answer_id=answer.pk,
        category=answer.category,
        category_label=answer.get_category_display(),
        answer_type=QuizKind.TARGETS[QuizKind.SITUATION],
        time_limit_ms=TIME_LIMITS_MS[QuizKind.SITUATION],
        sentence_kind=answer.kind,
    )
