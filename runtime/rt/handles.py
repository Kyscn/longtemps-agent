import re
import secrets


class Fault(Exception):
    def __init__(self, code='BAD_REQUEST', status=400):
        self.status = status
        self.code = code
        super().__init__(code)

    def body(self):
        return dict(ok=False, error=dict(code=self.code, retryable=self.status in (429,503),
                    message={'SOURCE_UNAVAILABLE':'这条记录当前不可访问。',
                             'SESSION_EXPIRED':'会话已失效，请重新加载。',
                             'VIEW_EPOCH_CONFLICT':'视图已更新，请刷新。',
                             'BACKPRESSURE':'写入队列已满，请稍后重试。'}.get(self.code,'请求未完成。')))


def check(test, code='BAD_REQUEST', status=400):
    if not test:
        raise Fault(code, status)


def opaque(prefix='v'):
    return prefix+'_'+secrets.token_urlsafe(24)


def identifier(s):
    check(type(s) is str and re.fullmatch('[a-zA-Z0-9_-]{1,64}', s))
    return s


# Prevent reflecting internal identifiers through model output / public excerpts.
PRIVATE = re.compile(r'(?i)(?:\b[rusdcf][0-9a-f]{24}\b|\b[0-9a-f]{40}\b|(?a:(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{43}(?![A-Za-z0-9_-]))|/(?:home|Users|tmp|etc|var|mnt|root)/|WriteTicket|authority\.db|runtime\.db|(?a:(?<![A-Za-z0-9_])[a-z]:[\\/](?!/))|\\\\|<think>|sk-[\w-]{12,}|Bearer\s+|\b(?:select|delete)\b.{0,160}\bfrom\b|\binsert\s+into\b)')


def public_text(s):
    check(not PRIVATE.search(s), 'UNSAFE_OUTPUT')
    return s


class Handles:
    def __init__(self, db):
        self.db = db

    def issue(self, node):
        row = self.db.execute('SELECT handle FROM handles WHERE node=?',(node,)).fetchone()
        if row:
            return row[0]
        h = opaque()
        self.db.execute('INSERT INTO handles VALUES(?,?)',(node,h))
        return h

    def resolve(self, handle):
        check(type(handle) is str and len(handle)>0)
        r = self.db.execute('SELECT node FROM handles WHERE handle=?',(handle,)).fetchone()
        return r[0] if r else None
