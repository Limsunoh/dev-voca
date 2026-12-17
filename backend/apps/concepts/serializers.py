from rest_framework import serializers

from apps.vocab.serializers import ChoiceLabelField

from . import audio
from .models import Topic, word_finder


class TopicRowSerializer(serializers.ModelSerializer):
    area_label = ChoiceLabelField("area")

    class Meta:
        model = Topic
        fields = ["id", "slug", "area", "area_label", "title", "summary", "card_count"]


class TopicSerializer(TopicRowSerializer):
    cards = serializers.SerializerMethodField()

    class Meta(TopicRowSerializer.Meta):
        fields = [*TopicRowSerializer.Meta.fields, "cards"]

    def get_cards(self, topic: Topic) -> list[dict]:
        """카드의 단어마다 단어 상세로 갈 번호(word_id)를, 카드마다 소리(audio)를 붙인다.

        단어장에 없거나 검수 대기인 단어는 null 이다. 넣을 때 번호를 적어 두지 않고 여기서
        찾는 것은 단어가 나중에 비공개로 바뀌거나 지워질 수 있어서다. 소리는 audio.py 머리에.
        """
        find = word_finder(topic.words.visible())
        return [
            {
                **card,
                "terms": [{**term, "word_id": find(term["term"])} for term in card["terms"]],
                "audio": audio.card_audio(topic.slug, number, card),
            }
            for number, card in enumerate(topic.cards, start=1)
        ]
