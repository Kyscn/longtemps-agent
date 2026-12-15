"""Independent 512-turn routine journal and unanswered questions. No benchmark dependencies."""
from itertools import product

TIMES='清早 上午 午后 傍晚 晚饭后 天黑前 周末 休息时'.split()
PLACES='家里 阳台 小区花园 河边 社区中心 书房 客厅 院子'.split()
TASKS='听了一会儿广播 读了几页散文 做了拉伸 画了张速写 看了会儿云 折了几只纸鹤 写了篇日记 练了一遍深呼吸'.split()
DIARY=[f'{t}我在{p}{a}。' for t,p,a in product(TIMES,PLACES,TASKS)]
QUESTIONS="""我的第一份工作是什么？
我在哪所学校读的高中？
我上一次乘飞机去了哪里？
我养的猫叫什么名字？
我最喜欢的乐队是哪支？
我第一次去滑雪是哪一年？
我在哪儿学的游泳？
我的毕业论文题目是什么？
我给妈妈买过什么生日礼物？
我最喜欢哪种水果？
我参加的比赛拿了第几名？
我的自行车是什么颜色？
我上次住的酒店叫什么？
我学过哪门外语？
我最喜欢的导演是谁？
我打算什么时候搬家？
我上次看牙花了多少钱？
我在哪家公司实习过？
我的驾照什么时候到期？
我给谁寄过明信片？
我读的散文是哪位作家写的？
我听的广播节目叫什么？
我练拉伸的教练是谁？
我的日记本是哪家店买的？
我在家里种了什么花？
我在阳台上晒过什么衣服？
我上次在河边钓到了什么鱼？
我在社区中心报了什么课？
我在书房换的灯多少钱？
我画速写用的是什么牌子的笔？
我把纸鹤送给了谁？
我在院子里种了什么树？""".splitlines()
assert len(set(DIARY))==512 and len(set(QUESTIONS))==32
