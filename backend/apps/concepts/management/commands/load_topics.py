"""개념 글(concepts/content/*.json)을 DB 에 넣는다.

    python manage.py load_topics                      모든 파일. 새 글과 바뀐 글은 검수 대기가 된다
    python manage.py load_topics A09                  이 주제만. 공개 중이어도 바뀌었으면 내려간다
    python manage.py load_topics A09 A16 --publish    이 주제를 넣고 공개한다
    python manage.py load_topics --dry-run            무엇이 바뀌는지만 보인다

글은 배포에 같이 실린다. 운영에서는 배포가 끝난 뒤 이 명령을 돌려야 화면에 나온다.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction

from apps.concepts import schema
from apps.concepts.models import Topic, word_finder
from apps.vocab.models import TERM_KEY, Word

# 이 칸이 바뀌면 다시 검수받는다. 순서와 분야는 글이 아니라서 바뀌어도 공개로 둔다.
CONTENT_FIELDS = ("title", "summary", "cards")


def link_words(topic: Topic, data: dict) -> list[str]:
    """카드와 words 에 적힌 단어를 잇는다. 단어장에 없는 말을 돌려준다."""
    wanted = dict.fromkeys(
        [term["term"] for card in data["cards"] for term in card["terms"]] + data["words"]
    )
    keys = [term.lower() for term in wanted]
    find = word_finder(Word.objects.alias(key=TERM_KEY).filter(key__in=keys))
    linked = {term: find(term) for term in wanted}
    topic.words.set([pk for pk in linked.values() if pk])
    return [term for term, pk in linked.items() if not pk]


class Command(BaseCommand):
    help = "개념 글 파일을 검사해 DB 에 넣습니다. --publish 를 주면 공개까지 합니다."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("codes", nargs="*", help="주제 번호(A09 ...). 없으면 모두.")
        parser.add_argument("--publish", action="store_true", help="적은 번호를 공개한다.")
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options) -> None:
        if options["publish"] and not options["codes"]:
            # 아직 아무도 안 읽은 글까지 한꺼번에 나가는 것을 막는다.
            raise CommandError("--publish 는 공개할 번호를 적어야 합니다.")
        try:
            files = schema.read_files()
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        if problems := schema.check_files(files):
            raise CommandError("글에 문제가 있어 아무것도 넣지 않았습니다.\n" + "\n".join(problems))

        by_code = {data["code"]: data for data in files.values()}
        if unknown := sorted(set(options["codes"]) - by_code.keys()):
            raise CommandError(f"파일이 없는 번호입니다: {' '.join(unknown)}")

        with transaction.atomic():
            for code in options["codes"] or sorted(by_code, key=schema.order_of):
                self._load(code, by_code[code], options["publish"])
            if options["dry_run"]:
                transaction.set_rollback(True)

        gone = Topic.objects.exclude(slug__in=files).values_list("slug", "is_reviewed")
        for slug, live in gone:
            state = "공개 중" if live else "비공개"
            self.stdout.write(self.style.WARNING(f"파일이 없는 주제가 DB 에 있음: {slug}({state})"))
        if options["dry_run"]:
            self.stdout.write(self.style.WARNING("--dry-run 이라 저장하지 않았습니다."))

    def _load(self, code: str, data: dict, publish: bool) -> None:
        topic = Topic.objects.filter(slug=data["slug"]).first() or Topic(slug=data["slug"])
        values = {
            "order": schema.order_of(code),
            "area": data["area"],
            "title": data["title"],
            "summary": data["summary"],
            "cards": data["cards"],
        }
        is_new = topic.pk is None
        changed = is_new or any(getattr(topic, name) != values[name] for name in CONTENT_FIELDS)
        for name, value in values.items():
            setattr(topic, name, value)
        topic.card_count = len(data["cards"])
        # 안 바뀐 글은 공개 상태를 건드리지 않는다.
        topic.is_reviewed = publish or (topic.is_reviewed and not changed)
        topic.save()
        missing = link_words(topic, data)

        what = "새로 넣음" if is_new else "바뀜" if changed else "그대로"
        state = "공개" if topic.is_reviewed else "검수 대기"
        self.stdout.write(f"{code} {data['title']}: {what}, {state}")
        if missing:
            self.stdout.write(f"    단어장에 없는 말: {', '.join(missing)}")
