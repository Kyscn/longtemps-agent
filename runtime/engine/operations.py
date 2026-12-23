import json
from .ledger_views import need,string
from .write_session import digest

class Operations:
    def key(self,op):
        return digest([self.scope,string(op,128)])

    def operation(self,op,method,args):
        sig=digest(args)
        if op is None:
            return None,sig,None
        key=self.key(op)
        row=self.db.execute('SELECT * FROM operations WHERE op=?',(key,)).fetchone()
        if row:
            need(row['method']==method and row['signature']==sig,'operation conflict')
            return key,sig,json.loads(row['result'])
        return key,sig,None

    def receipt(self,key,method,sig,result,subject=None):
        if key:
            self.db.execute('INSERT INTO operations VALUES(?,?,?,?,?)',(key,method,sig,json.dumps(result),subject))

    def operation_status(self,op_id):
        with self._tx('read'):
            key=self.key(op_id)
            row=self.db.execute('SELECT result FROM operations WHERE op=?',(key,)).fetchone()
            if not row:
                return dict(status='NOT_FOUND')
            if row[0] is None:
                return dict(status='INVALIDATED')
            return dict(status='COMMITTED',result=json.loads(row[0]))

    def finish_delivery(self,delivery_id,confirm,op_id):
        with self._tx('deliver'):
            key=self.key(delivery_id)
            if confirm:
                op,sig,prior=self.operation('ok-'+key if op_id is None else op_id,'confirm_delivery',key)
                if op_id is not None and prior=='DELIVERED':
                    return prior
            r=self.db.execute('SELECT node,state FROM deliveries WHERE id=?',(key,)).fetchone()
            need(r and r[1]=='PENDING_DELIVERY','delivery')
            self._own(r[0])
            if confirm:
                self._status(r[0],'active')
                need(self._visible(r[0]),'restricted')
            state='DELIVERED' if confirm else 'ABORTED'
            self.db.execute('UPDATE deliveries SET state=? WHERE id=?',(state,key))
            if confirm:
                self.receipt(op,'confirm_delivery',sig,state,r[0])
            else:
                self._status(r[0],state)
            return state

    def confirm_delivery(self,delivery_id,op_id=None):
        return self.finish_delivery(delivery_id,True,op_id)

    def abort_delivery(self,delivery_id):
        return self.finish_delivery(delivery_id,False,None)
