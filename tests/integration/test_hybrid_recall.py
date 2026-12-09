import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from persona_memory.app.demo import Story, context, creation
from persona_memory.retrieval.local_embedding import DIM, LocalEmbedding


class HybridRecallTests(unittest.TestCase):
    def setUp(self):
        self.story=Story(Path(self.enterContext(tempfile.TemporaryDirectory())))
        self.addCleanup(self.story.service.close)
        self.service=self.story.service
        self.service.retrieval_arm="hybrid"
        self.encoder=self.service.embedding
        text="青枫画展的备用钥匙放在大厅蓝色的抽屉里。"
        self.story.append(context("written"),"written/1",text,"嗯。")
        self.story.extract("written",[creation("written/1",text,"fact",text,[])])
        self.memory,=self.service.store.records(self.story.worker,"memories").values()

    def test_unreachable_and_timeout_preserve_lexical_material_and_limit_retries(self):
        for i,error in enumerate((ConnectionRefusedError(),TimeoutError())):
            encoder=LocalEmbedding()
            self.service.embedding=encoder
            with patch.object(encoder,"request",side_effect=error) as request:
                for j in range(2):
                    n=str(i)+str(j)
                    prepared=self.story.prepare(context("seek"+n),"ask"+n,"上次画展的备用钥匙收在哪儿？")
                    self.assertTrue(any("大厅蓝色" in item["text"] for item in prepared["public_items"]))
                    self.assertTrue(self.service.last_trace["vector"]["fallback"])
                self.assertEqual(1,request.call_count)
        self.assertEqual(0,self.service.store._db.execute("select count(*) from memory_vectors").fetchone()[0])

    def test_cache_keys_respect_revision_text_and_model_space(self):
        m=self.memory
        def search(memory):
            return self.encoder.similarities(self.service.store,m["role_id"],"钥匙在哪",[{"memory":memory}])[1]
        def fake(path,body=None,timeout=1):
            if path=="/api/tags":
                return {"models":[{"name":"qwen3-embedding:0.6b","digest":digest[0]}]}
            return {"embeddings":[[1.]+[0.]*(DIM-1) for _ in body["input"]]}
        digest=["v1"]
        with patch.object(self.encoder,"request",side_effect=fake):
            self.assertEqual(1,search(m)["misses"])
            self.assertEqual(1,search(m)["hits"])
            self.assertEqual(1,search({**m,"body":"不同的正文。"})["misses"])
            self.assertEqual(1,search({**m,"revision":m["revision"]+1})["misses"])
            digest[0]="v2"
            self.encoder.refresh_at=0
            self.assertEqual(1,search(m)["misses"])
            self.assertEqual(1,search(m)["hits"])
        self.assertEqual(3,self.service.store._db.execute("select count(*) from memory_vectors").fetchone()[0])
