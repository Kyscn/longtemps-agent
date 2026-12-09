import {readback,literal} from "./compact-readback.mjs";
import test from "node:test";
import assert from "node:assert/strict";
import {spawnSync} from "node:child_process";
import {fileURLToPath} from "node:url";
import {expressionContext, expressionQuery, ephemeralTailContext} from "../../dist/host/expression.js";

test("I10f live user turns survive Python selection and host rendering byte for byte", () => {
  const source = [
    "import sys,json;sys.path.insert(0,'tests/RC060')",
    "from test_user_records_rc14 import UserRecords,AT",
    "case=UserRecords();case.setUp()",
    "try:",
    " for label in ('left','right','right'):case.append('The silver spindle sits on the '+label+' side of the oak shelf. '+('The casing is copper. '*10))",
    " c={**case.ctx,'turn_id':'lookup','session_id':'lookup'}",
    " q='Where did I say I keep the silver spindle?'",
    " p=case.rpc('turn.prepare',c,dict(user_event_ref='ask',user_text=q,recent_public=[],with_inner_state=True,defer_emotion=True))",
    " t=case.rpc('memory.query',c,dict(user_event_ref='ask',query={}))",
    " print(json.dumps([q,p,t,[v['memory_id'] for v in case.s.events[(c['role_id'],'lookup','lookup')]['seen']]]))",
    "finally:case.doCleanups()",
  ].join("\n");
  const proc = spawnSync("python", ["-B", "-X", "utf8", "-c", source], {
    cwd: fileURLToPath(new URL("../../../", import.meta.url)), encoding: "utf8",
    env: {...process.env, PYTHONDONTWRITEBYTECODE: "1"},
  });
  assert.equal(proc.status, 0, proc.stderr);
  const [text, prepared, query, ids] = JSON.parse(proc.stdout);
  assert.ok(ids.length >= 2 && ids.every(id => id.startsWith("utter-")));
  const state = {c:{}, text, prepared};
  const main = [expressionContext(state), expressionQuery(state, query)].filter(Boolean).join("\n");
  assert.ok(Buffer.byteLength(main) <= 600);
  assert.ok(Buffer.byteLength(ephemeralTailContext(state)) <= 300);
  const actual = readback(main).map(row=>row.body);
  assert.deepEqual(actual, [...prepared.public_items, ...query.public_items].map(row => literal(row.text)));
  assert.ok(actual.every(row => !row.endsWith("…")));
});
