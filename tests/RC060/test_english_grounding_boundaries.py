"""Literal English evidence retains source offsets and governing context."""
import unittest

from persona_memory.consolidation import grounding as g
from persona_memory.consolidation.lexicon import DEFAULT
from persona_memory.consolidation.projection import literal_witnesses


class EnglishBoundaries(unittest.TestCase):
    def test_periods_and_character_offsets(self):
        for token in ("Dr.", "Mr.", "Mrs.", "Ms.", "Prof.", "Sr.", "Jr.", "St.", "vs.", "etc.",
                      "e.g.", "i.e.", "U.S.", "a.m.", "p.m.", "3.5", "0.6b", "v1.0.0", "server.py",
                      "example.com", "https://example.com/a.py", "..."):
            text = f'I noted {token} today. Can you help?'
            with self.subTest(token=token):
                self.assertEqual([text[a:b] for a,b in g.sentence_spans(text)], [f'I noted {token} today.', ' Can you help?'])
        text = 'I named my cat "Luna." Can you help?'
        self.assertEqual([text[a:b] for a,b in g.sentence_spans(text)], ['I named my cat "Luna."', ' Can you help?'])
        self.assertTrue(g.direct_statement(text, 'I named my cat "Luna."'))

    def test_statement_and_tail(self):
        text = "My cat is Luna. Wait—did I tell you?"
        self.assertTrue(g.direct_statement(text, "My cat is Luna."))
        self.assertFalse(g.direct_statement(text, text))
        self.assertFalse(g.direct_statement(text, "Wait—did I tell you?"))
        self.assertTrue(literal_witnesses("My cat is Luna.", {"u":["My cat is Luna."]}, {"u":{"text":text}}, DEFAULT))

    def test_protected_question_and_missing_punctuation(self):
        for text, quote in [("Did I say v1.0.0 is ready?", "v1.0.0 is ready"),
                            ("Dr. Smith? Are you sure?", "Dr. Smith"), ("Is it 3.5 km?", "3.5 km"),
                            ("Is my cat Luna", "my cat Luna"), ("Where do I work", "Where do I work")]:
            with self.subTest(text=text):
                self.assertFalse(g.direct_statement(text, quote))

    def test_governing_scope_and_literal_boundaries(self):
        for text, quote in [
                ('She said: "I changed my name. My cat is Luna." Any thoughts?', "My cat is Luna."),
                ('"My cat is Luna." That is what my friend said. Do you remember?', "My cat is Luna."),
                ("Imagine this. My cat is Luna. Are you ready?", "My cat is Luna."),
                ("Repeat after me. My cat is Luna. Is that clear?", "My cat is Luna."),
                ("If I go home my cat is Luna. Can you check?", "my cat is Luna."),
                ("I do not think my cat is Luna. Do you agree?", "my cat is Luna."),
                ("Clean my room. Is that clear?", "Clean my room."),
                ("Julia owns my chair. Can you help?", "Julia owns my chair."),
                ("Tell me my cat is Luna. Is that clear?", "my cat is Luna."),
                ("I met Luna yesterday. Can you help?", "I met Luna"),
                ("如果 my cat is Luna. Do you agree?", "my cat is Luna"),
                ("I met Luna. Can you check?", "i met Luna."),
                ("Dear Rachel  and Jack. Are you there?", "Dear Rachel and Jack.")]:
            with self.subTest(text=text):
                self.assertFalse(g.direct_statement(text, quote))

    def test_chinese_and_mixed_offsets(self):
        for text in ("我去过上海。你呢？", "我用 v1.0.0。你呢？", "我的猫叫 Luna. Can you help?"):
            self.assertEqual(list(g.sentence_spans(text)), [m.span() for m in g._SENTENCE.finditer(text)])
            self.assertEqual(list(g.english_period_spans(text)), [])
