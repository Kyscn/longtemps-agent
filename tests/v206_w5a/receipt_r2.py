"""Wave 5A-R4 receipts reflect the first observation, including partial runs."""
from evidence import *

def render(d,runs,total,commit=None):
    ok=d['status']==PASS
    clean=d.get('hygiene',{})
    rounds={k:v for run in runs.values() for k,v in run['offline'].items()}
    n=[sum(bool(x.get(k)) for x in rounds.values()) for k in ('attempted','finished','ok')]
    t=['| 项目 | 大白话速览 |','|---|---|',
       '| 结论 | '+('两档通过，可以按批准条件封箱' if ok else '快检通过，等待全量验收' if not d['exit_code'] else '首测未通过，已停止封箱')+' |',
       '| 源码 | '+('五份生产文件与冻结内容保持原样' if d.get('closing_verified') else '开闭核对尚未通过')+' |',
       '| 归档 | '+('三轮历史记录均已核对' if len(d.get('archives',{}))==3 else '历史记录尚待核实')+' |',
       '| 真机 | '+('本机模型冷启达标' if d['gates']['G1']=='PASS' else '本机冷启尚未通过全部检查')+' |',
       '| 回归 | '+('四轮质量摘要完全一致' if ok else '快检离线回归通过' if not d['exit_code'] else '未完成全部离线验收')+' |',
       '| 收工 | '+('本机服务已关，云费为零' if d.get('port')==10061 and clean.get('ollama')==0 else '本机服务状态尚待核实')+' |',
       '', '--- 技术附录 ---','', '# Longtemps v2.0.6 Wave 5A-R4','',
       f"**{d['status']}** · {MODE} / {PHASE} · 退出码 {d['exit_code']} · {BRANCH} · 基线 {BASE}",
       f"变更共 {total} 个文件，含继承的五个生产文件。"+
       (f"已本地提交 {commit}。" if commit else
        "生成回执时尚未提交。提交后用 `git log -1 --format=%H -- tests/v206_w5a/reports/交付回执.md` 读取包含本回执的完整提交号，文件无法自含该哈希。" if ok
        else "未暂存，未提交。"),'']
    if d['exit_code']:
        t.extend([f"停止于 {d.get('round',MODE)} / {d['current']}。{d.get('error')} {d.get('reason')} {d.get('stack')}。",
                  "保留首次输出，未补跑。RUNNING 代表尚未合拢，NOT_RUN 代表未执行。",''])
    def table(title,headers,rows):
        t.extend(['## '+title,'','| '+' | '.join(headers)+' |','|'+'---|'*len(headers)])
        t.extend('| '+' | '.join(map(str,row))+' |' for row in rows)
        t.append('')
    def get(m):return runs.get(m,{})
    modes=('fast','full')
    labels=['开闭、冻结与宿主回归','本机四批冷启','双预算召回','增量与权限','并发与前台',
            '撤权及幸存向量','宿主与十六项开关','十项故障、十二项盘点及八项拒答','离线契约及质量摘要']
    table('九项门禁',['门禁','内容',*modes],[(k,labels[i],*[get(m).get('gates',{}).get(k,'NOT_RUN') for m in modes]) for i,k in enumerate(GATES)])
    cold=[]
    scores=[]
    caps=[]
    for m in modes:
        run=get(m)
        for k in COLD:
            x=run.get('cold',{}).get(k,{})
            cold.append((m,k,x.get('warm',{}).get('elapsed_ms','—'),x.get('first_query_ms','—'),x.get('digest','NOT_RUN')))
        for b in ('600B','native'):
            x=run.get('scores',{}).get(b)
            scores.append((m,b,*([x['passed'],x['paraphrase'],x['other'],len(x['wrong']),len(x['foreign'])] if x else ['—']*5),
                           run.get('negative_fp','—'),run.get('raw_strict_gate','NOT_RUN'),run.get('approved_boundary_gate','NOT_RUN')))
        for load in ('quiet','regular'):
            for k in CAP:
                x=run.get('capacity',{}).get(load,{}).get(k,{})
                caps.append((m,load,k,(x.get('revoke') or {}).get('ms','—'),x.get('unchanged','—'),x.get('reencoded','—'),
                    x.get('correct','—'),run.get('overlap',{}).get(k,'—') if load=='regular' else '不适用'))
    table('G1 本机冷启',['档位','批次','预热 ms','首查 ms','模型 digest'],cold)
    t.extend([f"仅限本机 {MODEL}，固定摘要 {MODEL_HASH}。冷启预热上限 60000 ms。",''])
    table('G2 双栏裁决',['档位','预算','通过 /60','意译 /10','其他 /50','错事实','异源','误召 /32','原严格条件','批准条件'],scores)
    t.extend(['余弦阈值 0.55。原严格条件要求至少 58 题、意译至少 8 题、负库零误召。批准条件要求至少 52 题、非意译 50 题、错误事实与异源错归均为零、误召至多 9 题。',''])
    table('G5 万条撤权',['档位','负载','组别','ms','幸存','重编','正确','并发重叠'],caps)
    t.extend(['安静负载两组均须 ≤350 ms。常规负载强制正确性和并发重叠，耗时只作观测。',''])
    rpc={m:{x['case']:'PASS' if x['ok'] else 'HOLD' for x in get(m).get('g7_rpc_fail_closed',[])} for m in modes}
    table('G7 失败时关闭的专项',['用例',*modes],[(k,*[rpc[m].get(k,'NOT_RUN') for m in modes]) for k in RPC])
    results=[]
    for folder in ROUNDS['fast']+ROUNDS['full']:
        x=rounds.get(folder,{})
        c=x.get('categories',{})
        results.append((folder,'PASS' if x.get('ok') else 'HOLD' if x else 'NOT_RUN',*[c.get(k,'—') for k in TOTALS],
                        x.get('dsh','—'),x.get('w1','—'),x.get('quality','—')))
    table('G8 四轮离线回归',['轮次','状态','总计','通过','已知','跳过','替代','新增','DSH /236','W1 /23','质量 SHA-256'],results)
    t.extend([f"尝试 {n[0]} 轮，完成 {n[1]} 轮，通过 {n[2]} 轮。基线 1163 = 1143 + 3 + 2 + 15，new = 0。目标质量摘要 {QUALITY}。",
              '通过轮须逐套匹配前两轮归档，T06 为 26 通过且仅跳过 test_linked_path_cannot_address_external_file，V20 仅跳过 test_rpc_installed_loopback_embedding。另核验 privacy 60/60、S 64、I 144、general 13、checkpoints 48。',''])
    for key,x in rounds.items():
        if not x.get('ok'):
            t.extend([f"中断轮 {key}，实测详情见 {key}/regression_contract.json。{x.get('T06',x.get('progress',[]))}。没有质量摘要的轮次不计为通过。",''])
    a=d.get('archives',{})
    table('历史证据',['目录','文件','核验报告','引用前轮','清单 SHA-256','树 SHA-256'],
          [(k,v['files'],v['verified'],v['nested'],v['manifest'],v['tree']) for k,v in sorted(a.items())])
    if len(a)==3:
        t.extend(['三轮历史归档中的报告证据与各自原始清单全部匹配，原始清单自身 SHA-256 独立固定。历史源码条目按各轮快照保留，不要求后续工作树恢复旧版本。',
                  f"第三轮首份输出的六份副本及内层 740 项已核验，清单 {a[R3.name]['inner']}。",''])
    table('继承自 R3 的生产文件，本轮生产零新增改动',['文件','工作树原始 SHA-256'],[(p,d['production'][p]) for p in PRODUCTION])
    t.extend([f"候选清单 {CANDIDATE}，规范化映射 {MAPPING}，冻结清单 {FROZEN}。",
        f"开闭核对 {d.get('closing_verified',False)}，冻结树 {d.get('trees','—')}，版本 {d.get('versions','—')}，表 {d.get('ddl','—')}，证书字段 {d.get('fields','—')}。",
        f"收工检查 {clean}，阻塞探测 127.0.0.1:11434 返回 {d.get('port','—')}。CPU {d['cpu']}，子进程创建标志 {d['flags']}。",
        '仅在独立临时库实测。未改桌面现网、真实记忆库、远端、主分支或旧标签。云端调用 0，云费 ¥0。无法核验执行模型及推理、加速档位。'])
    return ('\n'.join(t)+'\n').encode()

def publish(d):
    runs={MODE:d}
    if MODE=='full':runs['fast']=read(REPORTS/'fast/result.json')
    summary=dict(d,offline={k:v for run in runs.values() for k,v in run['offline'].items()},
                 exits={k:v['exit_code'] for k,v in runs.items()})
    summary['round_status']={k:('PASS' if summary['offline'][k]['ok'] else 'HOLD') if k in summary['offline'] else 'NOT_RUN'
                             for k in ROUNDS['fast']+ROUNDS['full']}
    planned={REPORTS/n for n in ('summary.json','交付回执.md','sha256_manifest.json')}
    if SLOT.is_dir():planned.update(SLOT/n for n in ('result.json','summary.json','交付回执.md','seal.json','evidence_manifest.json'))
    total=len(set(regular(HERE))|planned)+len(PRODUCTION)
    report=render(d,runs,total)
    if SLOT.is_dir():
        exclusive(SLOT/'result.json',d)
        exclusive(SLOT/'summary.json',summary)
        with (SLOT/'交付回执.md').open('xb') as stream:stream.write(report)
        exclusive(SLOT/'seal.json',dict(**identity(),status=d['status'],exit_code=d['exit_code'],result=filehash(SLOT/'result.json')))
        exclusive(SLOT/'evidence_manifest.json',hashes(SLOT))
        validate_manifest(SLOT,'evidence_manifest.json',set(hashes(SLOT))-{'evidence_manifest.json'})
        if d['status']=='FAST_PASS':fast_proof()
    save(REPORTS/'summary.json',summary)
    (REPORTS/'交付回执.md').write_bytes(report)
    save(REPORTS/'sha256_manifest.json',manifest())
    assert manifest()==read(REPORTS/'sha256_manifest.json')
