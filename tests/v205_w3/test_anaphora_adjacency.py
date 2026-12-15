from w3_fixture import Fixture


class Continuation(Fixture):
    def test_one_hop(self):
        self.put("a","庄师傅领走了测距仪。")
        self.put("b","他把它安在车顶。")
        self.put("c","他把它装进背包。")
        result = self.ask("庄师傅把测距仪安在哪？")
        self.assertEqual(result.proof_ids,("a","b"))
        self.assertIn("[用户续述]他把它",result.text)
        self.assertNotIn("背包",result.text)

    def test_competing_referents(self):
        self.put("d","我取了图纸和清单。")
        self.put("e","它是过期的。")
        self.assertNotIn("用户续述",self.ask("图纸是什么状态？").text)
