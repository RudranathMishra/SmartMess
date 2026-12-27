"""Basic database invariants for the dependency-free demo."""
import datetime
import base64
import io
import json
from types import MethodType
import os
import tempfile
import unittest
from unittest.mock import patch
import app

def api_call(method,path,body=None,token=None):
    """Invoke the real HTTP handler without opening a network socket."""
    handler=app.Handler.__new__(app.Handler)
    raw=json.dumps(body or {}).encode('utf-8')
    handler.path=path
    handler.headers={'Content-Length':str(len(raw)),**({'Authorization':'Bearer '+token} if token else {})}
    handler.rfile=io.BytesIO(raw); handler.wfile=io.BytesIO(); handler.status=200
    handler.send_response=MethodType(lambda self,status:setattr(self,'status',status),handler)
    handler.send_header=MethodType(lambda self,*args:None,handler); handler.end_headers=MethodType(lambda self:None,handler)
    getattr(handler,'do_'+method)()
    payload=handler.wfile.getvalue()
    try:data=json.loads(payload)
    except json.JSONDecodeError:data=payload
    return handler.status,data

class SmartMessDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=app.ROOT)
        self.old_db = app.DB
        app.DB = os.path.join(self.tmp.name, 'test.db')
        app.SESSIONS.clear()
        app.LOGIN_FAILURES.clear()
        with patch.dict(os.environ, {'SMARTMESS_SEED_DEMO':'1'}):
            app.init()

    def tearDown(self):
        app.DB = self.old_db
        self.tmp.cleanup()

    def test_seed_has_role_accounts_students_and_menus(self):
        c = app.connect()
        self.assertEqual(c.execute('pragma user_version').fetchone()[0],8)
        self.assertGreaterEqual(c.execute("select count(*) from users where role='student'").fetchone()[0], 50)
        self.assertEqual(c.execute("select count(distinct role) from users").fetchone()[0], 4)
        self.assertGreater(c.execute('select count(*) from menus').fetchone()[0], 50)
        c.close()

    def test_all_four_roles_login_and_static_assets_are_public(self):
        for email,role in [('student@smartmess.demo','student'),('manager@smartmess.demo','manager'),('staff@smartmess.demo','staff'),('admin@smartmess.demo','admin')]:
            status,result=api_call('POST','/api/login',{'email':email,'password':'mess123'})
            self.assertEqual(status,200);self.assertEqual(result['user']['role'],role)
        self.assertEqual(api_call('GET','/')[0],200)
        self.assertEqual(api_call('GET','/app.js')[0],200)
        self.assertEqual(api_call('GET','/style.css')[0],200)
        self.assertEqual(api_call('GET','/api/admin/summary')[0],401)

    def test_session_expires_and_logout_invalidates_it(self):
        token=self.login_as('student@smartmess.demo')
        user,expires=app.SESSIONS[token];app.SESSIONS[token]=(user,datetime.datetime.now()-datetime.timedelta(seconds=1))
        self.assertEqual(api_call('GET','/api/me',token=token)[0],401)
        token=self.login_as('student@smartmess.demo')
        self.assertEqual(api_call('DELETE','/api/logout',token=token)[0],200)
        self.assertEqual(api_call('GET','/api/me',token=token)[0],401)

    def test_payment_api_pending_reserves_balance_then_confirms_once(self):
        student=self.login_as('student@smartmess.demo');manager=self.login_as('manager@smartmess.demo')
        fee=api_call('GET','/api/fees',token=student)[1]['fees'][0]
        self.assertEqual(api_call('POST','/api/payment',{'fee_id':fee['id'],'amount':fee['amount']},manager)[0],403)
        status,payment=api_call('POST','/api/payment',{'fee_id':fee['id'],'amount':fee['amount']},student);self.assertEqual(status,200)
        self.assertEqual(api_call('POST','/api/payment',{'fee_id':fee['id'],'amount':1},student)[0],400)
        self.assertEqual(api_call('POST',f"/api/payment/{payment['id']}/confirm-demo",{},manager)[0],403)
        with patch('app.secrets.randbelow',return_value=1):
            self.assertEqual(api_call('POST',f"/api/payment/{payment['id']}/confirm-demo",{},student)[0],200)
        self.assertEqual(api_call('POST',f"/api/payment/{payment['id']}/confirm-demo",{},student)[0],400)
        self.assertEqual(api_call('GET','/api/fees',token=student)[1]['fees'][0]['status'],'Paid')

    def login_as(self,email):
        status,result=api_call('POST','/api/login',{'email':email,'password':'mess123'})
        self.assertEqual(status,200)
        return result['token']

    def test_role_checks_and_admin_operations_are_saved_and_visible(self):
        student=self.login_as('student@smartmess.demo'); manager=self.login_as('manager@smartmess.demo'); staff=self.login_as('staff@smartmess.demo')
        self.assertEqual(api_call('GET','/api/admin/summary',token=student)[0],403)
        self.assertEqual(api_call('GET','/api/service/today',token=student)[0],403)
        self.assertEqual(api_call('POST','/api/menu',{'date':'2026-12-15','meal':'Lunch','items':'Rice','capacity':10,'deadline':'2026-12-14T20:00:00'},student)[0],403)
        self.assertEqual(api_call('POST','/api/book',{'menu_id':1},staff)[0],403)
        status,created=api_call('POST','/api/notice',{'title':'Audit notice','body':'Saved in sqlite'},manager)
        self.assertEqual(status,200)
        self.assertIn('Audit notice',[n['title'] for n in api_call('GET','/api/dashboard',token=student)[1]['notices']])
        status,summary=api_call('GET','/api/admin/summary',token=manager); self.assertEqual(status,200)
        item=summary['inventory'][0]; before=item['quantity']
        self.assertEqual(api_call('POST','/api/inventory',{'id':item['id'],'delta':-1},manager)[0],200)
        c=app.connect(); self.assertEqual(c.execute('select quantity from inventory where id=?',(item['id'],)).fetchone()[0],before-1); c.close()
        self.assertEqual(api_call('POST','/api/inventory',{'id':item['id'],'delta':-100000},manager)[0],400)
        self.assertEqual(api_call('POST','/api/expense',{'category':'Produce','amount':125.5,'note':'audit'},manager)[0],200)
        self.assertEqual(api_call('POST','/api/expense',{'category':'Produce','amount':-2},manager)[0],400)
        status,summary=api_call('GET','/api/admin/summary',token=manager); self.assertTrue(any(x['category']=='Produce' for x in summary['expenses']))
        app.init() # same database reopened/reinitialized, not a reset
        self.assertIn('Audit notice',[n['title'] for n in api_call('GET','/api/dashboard',token=student)[1]['notices']])

    def test_admin_notices_route_is_get_only_and_role_protected(self):
        manager=self.login_as('manager@smartmess.demo')
        student=self.login_as('student@smartmess.demo')
        self.assertEqual(api_call('GET','/api/admin/notices')[0],401)
        status,_=api_call('POST','/api/notice',{'title':'Operations notice','body':'Visible to admin'},manager)
        self.assertEqual(status,200)
        status,notices=api_call('GET','/api/admin/notices',token=manager)
        self.assertEqual(status,200)
        self.assertIn('Operations notice',[notice['title'] for notice in notices])
        self.assertEqual(api_call('GET','/api/admin/notices',token=student)[0],403)

    def test_booking_deadline_capacity_duplicate_cancel_and_rejection(self):
        student=self.login_as('student@smartmess.demo'); other=self.login_as('student1@smartmess.demo'); admin=self.login_as('admin@smartmess.demo')
        day=(datetime.date.today()+datetime.timedelta(days=26)); deadline=(datetime.datetime.now()+datetime.timedelta(hours=2)).isoformat(timespec='seconds')
        status,_=api_call('POST','/api/menu',{'date':day.isoformat(),'meal':'Dinner','items':'Test meal','capacity':1,'deadline':deadline},admin);self.assertEqual(status,200)
        c=app.connect();menu=c.execute('select id from menus where date=? and meal=?',(day.isoformat(),'Dinner')).fetchone()['id'];c.close()
        self.assertEqual(api_call('GET','/api/menus',token=student)[0],200)
        status,_=api_call('POST','/api/book',{'menu_id':menu},student);self.assertEqual(status,200)
        self.assertEqual(api_call('POST','/api/book',{'menu_id':menu},student)[0],409)
        self.assertEqual(api_call('POST','/api/book',{'menu_id':menu},other)[0],400)
        c=app.connect();booking=c.execute('select id from bookings where menu_id=?',(menu,)).fetchone()['id'];c.close()
        self.assertEqual(api_call('POST','/api/cancel',{'id':booking},student)[0],200)
        c=app.connect();self.assertEqual(c.execute('select status from bookings where id=?',(booking,)).fetchone()['status'],'cancelled')
        c.close()
        self.assertEqual(api_call('POST','/api/book',{'menu_id':menu},student)[0],200)
        self.assertEqual(api_call('POST','/api/book',{'menu_id':menu},other)[0],400)
        self.assertEqual(api_call('POST','/api/cancel',{'id':booking},other)[0],404)
        past_deadline=(datetime.datetime.now()-datetime.timedelta(hours=1)).isoformat(timespec='seconds')
        c=app.connect()
        c.execute('insert into menus(date,meal,items,capacity,deadline) values(?,?,?,?,?)',(day.isoformat(),'Breakfast','Past cutoff',3,past_deadline)); past=c.execute('select id from menus where date=? and meal=?',(day.isoformat(),'Breakfast')).fetchone()['id']
        c.execute('insert into bookings(user_id,menu_id,status,created) values(?,?,\'booked\',?)',(c.execute("select id from users where email='student@smartmess.demo'").fetchone()['id'],past,datetime.datetime.now().isoformat())); expired_booking=c.execute('select id from bookings where menu_id=?',(past,)).fetchone()['id'];c.commit()
        self.assertEqual(api_call('POST','/api/book',{'menu_id':past},student)[0],400)
        self.assertEqual(api_call('POST','/api/cancel',{'id':expired_booking},student)[0],400)
        c.close()

    def test_student_requests_manager_decisions_and_fee_admin_validation(self):
        student=self.login_as('student@smartmess.demo');manager=self.login_as('manager@smartmess.demo')
        self.assertEqual(api_call('POST','/api/request',{'kind':'Complaint','message':'Food was cold'},student)[0],200)
        request=api_call('GET','/api/admin/summary',token=manager)[1]['requests'][0]
        self.assertEqual(api_call('PUT',f"/api/requests/{request['id']}",{'status':'Approved'},manager)[0],200)
        self.assertEqual(api_call('GET','/api/requests',token=student)[1][0]['status'],'Approved')
        self.assertEqual(api_call('PUT',f"/api/requests/{request['id']}",{'status':'anything'},manager)[0],400)
        self.assertEqual(api_call('POST','/api/request',{'kind':'Leave','message':'Away for a day'},student)[0],200)
        rejected=api_call('GET','/api/admin/summary',token=manager)[1]['requests'][0]
        self.assertEqual(api_call('PUT',f"/api/requests/{rejected['id']}",{'status':'Rejected'},manager)[0],200)
        self.assertEqual(api_call('GET','/api/requests',token=student)[1][0]['status'],'Rejected')
        self.assertEqual(api_call('POST','/api/admin/fee',{'roll':'CS2024001','month':'2026-12','amount':4000},manager)[0],200)
        self.assertEqual(api_call('POST','/api/admin/fee',{'roll':'CS2024001','month':'2026-13','amount':4000},manager)[0],400)

    def test_inventory_and_relationship_integrity_block_bad_rows(self):
        c=app.connect()
        with self.assertRaises(Exception):c.execute("insert into attendance(user_id,menu_id,at,method) values(999,999,'now','manual')")
        with self.assertRaises(Exception):c.execute("insert into fees(user_id,month,amount) values(999,'2026-11',3500)")
        with self.assertRaises(Exception):c.execute("insert into requests(user_id,kind,message,created) values(999,'Complaint','bad','now')")
        with self.assertRaises(Exception):c.execute("insert into tokens(id,user_id,menu_id,expires) values('orphan',999,999,'now')")
        item=c.execute('select id from inventory limit 1').fetchone()['id'];
        with self.assertRaises(ValueError):app.update_inventory(c,item,-100000)
        c.close()

    def test_booking_unique_per_student_and_meal(self):
        c = app.connect()
        student = c.execute("select id from users where email='student@smartmess.demo'").fetchone()['id']
        menu = c.execute("select id from menus where date>? limit 1", (datetime.date.today().isoformat(),)).fetchone()['id']
        c.execute('insert into bookings(user_id,menu_id,created) values(?,?,?)', (student, menu, datetime.datetime.now().isoformat()))
        with self.assertRaises(Exception):
            c.execute('insert into bookings(user_id,menu_id,created) values(?,?,?)', (student, menu, datetime.datetime.now().isoformat()))
        c.close()

    def test_token_issue_redeem_and_replay_rejection_records_attendance(self):
        c = app.connect()
        student = c.execute("select id from users where email='student@smartmess.demo'").fetchone()['id']
        manager = c.execute("select id from users where role='staff' limit 1").fetchone()['id']
        menu = c.execute("select id from menus where date=? order by id limit 1", (datetime.date.today().isoformat(),)).fetchone()['id']
        issued = app.issue_meal_token(c, student, menu)
        c.commit()
        redeemed = app.redeem_meal_token(c, issued['code'], manager)
        self.assertEqual(redeemed['student_id'], student)
        self.assertEqual(c.execute('select method from attendance where user_id=? and menu_id=?',(student,menu)).fetchone()['method'],'token')
        with self.assertRaisesRegex(ValueError, 'already been redeemed'):
            app.redeem_meal_token(c, issued['code'], manager)
        c.close()

    def test_manual_attendance_records_staff_and_blocks_duplicate(self):
        c=app.connect(); student=c.execute("select id from users where email='student@smartmess.demo'").fetchone()['id']; staff=c.execute("select id from users where role='staff'").fetchone()['id']
        menu=c.execute("select id from menus where date=? order by id limit 1",(datetime.date.today().isoformat(),)).fetchone()['id']
        app.record_attendance(c,student,menu,'manual',staff,'Walk-in check-in');c.commit()
        row=c.execute('select method,staff_id,reason from attendance where user_id=? and menu_id=?',(student,menu)).fetchone()
        self.assertEqual((row['method'],row['staff_id'],row['reason']),('manual',staff,'Walk-in check-in'))
        with self.assertRaises(Exception):app.record_attendance(c,student,menu,'manual',staff,'second attempt')
        c.close()

    def test_expired_token_cannot_be_redeemed(self):
        c=app.connect(); student=c.execute("select id from users where email='student@smartmess.demo'").fetchone()['id']; staff=c.execute("select id from users where role='staff'").fetchone()['id']
        menu=c.execute("select id from menus where date=? order by id limit 1",(datetime.date.today().isoformat(),)).fetchone()['id']
        issued=app.issue_meal_token(c,student,menu);expired=(datetime.datetime.now()-datetime.timedelta(hours=1)).isoformat();c.execute('update tokens set expires=? where id=?',(expired,issued['code']));c.execute('update service_tokens set expires=? where id=?',(expired,issued['code']));c.commit()
        with self.assertRaisesRegex(ValueError,'expired'):app.redeem_meal_token(c,issued['code'],staff)
        self.assertEqual(c.execute('select count(*) from attendance where user_id=?',(student,)).fetchone()[0],0);c.close()

    def test_demo_payment_updates_balance_once_and_has_reference(self):
        c=app.connect(); student=c.execute("select id from users where email='student@smartmess.demo'").fetchone()['id']; fee=c.execute("select * from fees where user_id=? order by id desc limit 1",(student,)).fetchone()
        c.execute("insert into payments(fee_id,user_id,amount,method,status,reference,created) values(?,?,?,'Demo payment','Pending','DEMO-TEST','2026-11-27T10:00:00')",(fee['id'],student,1000)); c.commit()
        p=app.confirm_demo_payment(c,1,student)
        updated=c.execute('select * from fees where id=?',(fee['id'],)).fetchone()
        self.assertEqual(p['status'],'Paid');self.assertEqual(updated['paid'],1000);self.assertEqual(updated['status'],'Partially Paid')
        with self.assertRaisesRegex(ValueError,'pending'):app.confirm_demo_payment(c,1,student)
        c.close()

    def test_student_profile_food_order_payment_and_token_redemption(self):
        student=self.login_as('student@smartmess.demo');staff=self.login_as('staff@smartmess.demo')
        profile=api_call('GET','/api/profile',token=student)[1]
        self.assertEqual(profile['roll'],'CS2024001')
        self.assertEqual(api_call('PUT','/api/profile',{'email':'updated@smartmess.demo','phone':'9111111111'},student)[0],200)
        self.assertEqual(api_call('PUT','/api/profile',{'email':'bad','phone':'x'},student)[0],400)
        items=api_call('GET','/api/food/items',token=student)[1]
        food=next(i for i in items if i['category']=='Food Court')
        staff=self.login_as('staff@smartmess.demo')
        self.assertEqual(api_call('PUT',f"/api/food/items/{food['id']}",{'name':'Revised '+food['name'],'price':77,'available':True,'category':'Food Court'},staff)[0],200)
        food=next(i for i in api_call('GET','/api/food/items',token=student)[1] if i['id']==food['id'])
        status,order=api_call('POST','/api/orders',{'items':[{'item_id':food['id'],'quantity':2}]},student)
        self.assertEqual(status,200)
        unpaid=api_call('POST','/api/orders',{'items':[{'item_id':food['id'],'quantity':1}]},student)[1]
        self.assertEqual(api_call('PUT',f"/api/orders/{unpaid['id']}",{'status':'Cancelled'},student)[0],200)
        with patch('app.secrets.randbelow',return_value=1):
            status,payment=api_call('POST',f"/api/orders/{order['id']}/pay-demo",{},student)
        self.assertEqual(status,200);self.assertEqual(payment['status'],'Paid')
        self.assertTrue(payment['token'])
        self.assertEqual(api_call('PUT',f"/api/orders/{order['id']}",{'status':'Cancelled'},student)[0],403)
        self.assertEqual(api_call('POST','/api/token/redeem',{'code':payment['token']},staff)[0],200)
        self.assertEqual(api_call('POST','/api/token/redeem',{'code':payment['token']},staff)[0],400)

    def test_attendance_summary_and_admin_student_permission(self):
        student=self.login_as('student@smartmess.demo');manager=self.login_as('manager@smartmess.demo')
        self.assertEqual(api_call('GET','/api/admin/students',token=student)[0],403)
        status,rows=api_call('GET','/api/admin/students',token=manager)
        self.assertEqual(status,200);self.assertGreaterEqual(len(rows),50)
        self.assertIn('percentage',api_call('GET','/api/attendance/summary',token=student)[1])
        self.assertEqual(api_call('POST','/api/admin/settings',{'default_capacity':123,'booking_deadline_hours':8},manager)[0],200)
        day=(datetime.date.today()+datetime.timedelta(days=20)).isoformat()
        self.assertEqual(api_call('POST','/api/menu',{'date':day,'meal':'Dinner','items':'Rice and dal'},manager)[0],200)
        c=app.connect();menu=c.execute('select capacity,deadline from menus where date=? and meal=\'Dinner\'',(day,)).fetchone();c.close()
        self.assertEqual(menu['capacity'],123)

    def test_structured_leave_complaint_review_and_student_management(self):
        student=self.login_as('student@smartmess.demo');manager=self.login_as('manager@smartmess.demo')
        status,leave=api_call('POST','/api/leave',{'start_date':'2026-12-02','end_date':'2026-12-03','meals':['Breakfast','Dinner'],'reason':'Family trip','last_minute':True},student)
        self.assertEqual(status,200)
        manager_leave=next(x for x in api_call('GET','/api/admin/summary',token=manager)[1]['requests'] if x['id']==leave['request_id'])
        self.assertEqual((manager_leave['leave_start'],manager_leave['leave_end'],manager_leave['last_minute']),('2026-12-02','2026-12-03',1))
        self.assertEqual(api_call('POST','/api/leave',{'start_date':'bad','end_date':'bad','meals':[],'reason':''},student)[0],400)
        status,complaint=api_call('POST','/api/complaints',{'category':'Hygiene','title':'Dining room','description':'Please clean table area','photo_data':'data:image/png;base64,iVBORw0KGgo='},student)
        self.assertEqual(status,200);self.assertTrue(complaint['complaint_id'].startswith('SM-'))
        self.assertEqual(api_call('POST','/api/complaints',{'category':'Other','title':'Anonymous','description':'Not enabled yet','anonymous':True},student)[0],400)
        self.assertEqual(api_call('POST','/api/admin/settings',{'anonymous_feedback':True},manager)[0],200)
        _,anonymous=api_call('POST','/api/complaints',{'category':'Other','title':'Anonymous','description':'Private feedback','anonymous':True},student)
        anon_id=int(anonymous['complaint_id'].split('-')[1])
        self.assertEqual(next(x['name'] for x in api_call('GET','/api/admin/summary',token=manager)[1]['requests'] if x['id']==anon_id),'Anonymous')
        self.assertEqual(api_call('GET','/api/admin/complaints',token=student)[0],403)
        listed=api_call('GET','/api/admin/complaints',token=manager)[1]
        cid=next(x['id'] for x in listed if x['title']=='Dining room')
        self.assertTrue(next(x for x in listed if x['id']==cid)['photo_data'].startswith('data:image/png'))
        self.assertEqual(api_call('PUT',f'/api/complaints/{cid}',{'status':'Resolved','manager_response':'Cleaned'},manager)[0],200)
        student_complaint=next(x for x in api_call('GET','/api/requests',token=student)[1] if x['id']==cid)
        self.assertEqual(student_complaint['manager_response'],'Cleaned');self.assertTrue(student_complaint['history'])
        self.assertEqual(api_call('POST','/api/admin/students',{'name':'New Test','roll':'NEW2026','email':'new@test.demo','password':'strongpass'},manager)[0],200)
        sid=next(x['id'] for x in api_call('GET','/api/admin/students',token=manager)[1] if x['roll']=='NEW2026')
        self.assertEqual(api_call('PUT',f'/api/admin/students/{sid}',{'name':'New Name','roll':'NEW2026','email':'new@test.demo','department':'Science','academic_year':'2026','hostel':'Tagore','room':'B-2','phone':'9000000001','mess_status':'Inactive','active':False},manager)[0],200)
        updated=next(x for x in api_call('GET','/api/admin/students',token=manager)[1] if x['id']==sid)
        self.assertEqual((updated['mess_status'],updated['active']),('Inactive',0))

    def test_phase3_students_fees_and_history_are_persistent(self):
        manager=self.login_as('manager@smartmess.demo');student=self.login_as('student@smartmess.demo')
        status,created=api_call('POST','/api/admin/students/import',{'csv':'name,roll,email,department,academic_year,hostel,room,phone\nCSV Student,CSV2026,csv2026@test.demo,Science,2026,North,A-4,9000000000'},manager)
        self.assertEqual(status,200);self.assertEqual(created['created'],1)
        rows=api_call('GET','/api/admin/students?q=CSV2026',token=manager)[1];sid=next(r['id'] for r in rows if r['roll']=='CSV2026')
        self.assertEqual(api_call('GET',f'/api/admin/students/{sid}/history',token=manager)[0],200)
        self.assertTrue(api_call('GET','/api/admin/students.csv',token=manager)[1].startswith(b'id,'))
        fee=api_call('GET','/api/fees',token=student)[1]['fees'][0]
        self.assertEqual(api_call('POST','/api/admin/offline-payment',{'fee_id':fee['id'],'amount':125,'method':'Cash'},student)[0],403)
        status,payment=api_call('POST','/api/admin/offline-payment',{'fee_id':fee['id'],'amount':125,'method':'Cash'},manager)
        self.assertEqual(status,200)
        c=app.connect();self.assertEqual(c.execute('select paid from fees where id=?',(fee['id'],)).fetchone()[0],fee['paid']+125);c.close()
        fees=api_call('GET','/api/admin/fees',token=manager)[1]
        self.assertGreaterEqual(fees['collection'],125)
        self.assertTrue(api_call('GET','/api/admin/fees/report.csv',token=manager)[1].startswith(b'name,'))
        self.assertEqual(api_call('DELETE',f'/api/admin/students/{sid}',token=student)[0],403)
        self.assertEqual(api_call('DELETE',f'/api/admin/students/{sid}',token=manager)[0],200)
        c=app.connect();self.assertEqual(c.execute('select active from users where id=?',(sid,)).fetchone()[0],0);c.close()
        self.assertEqual(api_call('GET',f'/api/admin/students/{sid}/history',token=manager)[0],200)

    def test_phase3_workers_inventory_suppliers_and_purchase_receiving(self):
        manager=self.login_as('manager@smartmess.demo');student=self.login_as('student@smartmess.demo')
        self.assertEqual(api_call('GET','/api/admin/workers',token=student)[0],403)
        status,supplier=api_call('POST','/api/admin/suppliers',{'name':'Phase 3 Produce','phone':'9000001111','items':['Tomato']},manager);self.assertEqual(status,200)
        status,item=api_call('POST','/api/admin/inventory',{'item':'Phase 3 Tomato','quantity':10,'unit':'kg','minimum_stock':3,'purchase_price':20,'supplier_id':supplier['id'],'category':'Raw material'},manager);self.assertEqual(status,200)
        item_id=item['id']
        self.assertEqual(api_call('POST','/api/admin/inventory/transaction',{'inventory_id':item_id,'type':'Wastage','quantity':2,'note':'damaged'},manager)[0],200)
        c=app.connect();self.assertEqual(c.execute('select quantity from inventory where id=?',(item_id,)).fetchone()[0],8);c.close()
        self.assertEqual(api_call('GET','/api/admin/inventory/transactions',token=manager)[0],200)
        status,worker=api_call('POST','/api/admin/workers',{'name':'Test Cook','role':'Cook','contact':'9000002222','joined':datetime.date.today().isoformat(),'salary':18000},manager);self.assertEqual(status,200)
        wid=worker['id']
        self.assertEqual(api_call('POST','/api/admin/worker-attendance',{'worker_id':wid,'day':datetime.date.today().isoformat(),'status':'Present'},manager)[0],200)
        self.assertEqual(api_call('POST','/api/admin/worker-leaves',{'worker_id':wid,'start_date':'2026-12-01','end_date':'2026-12-02','reason':'Personal'},manager)[0],200)
        self.assertEqual(api_call('POST','/api/admin/worker-salary-payment',{'worker_id':wid,'month':datetime.date.today().strftime('%Y-%m'),'amount':2000},manager)[0],200)
        self.assertEqual(api_call('POST','/api/admin/worker-salary-payment',{'worker_id':wid,'month':datetime.date.today().strftime('%Y-%m'),'amount':99999},manager)[0],400)
        _,order=api_call('POST','/api/admin/purchases',{'supplier_id':supplier['id'],'order_date':datetime.date.today().isoformat(),'expected_delivery':'2026-12-01','status':'Ordered','items':[{'inventory_id':item_id,'item_name':'Phase 3 Tomato','category':'Raw material','unit':'kg','ordered_qty':5,'unit_price':22}]},manager)
        self.assertEqual(api_call('GET','/api/admin/purchases',token=student)[0],403)
        order_row=next(x for x in api_call('GET','/api/admin/purchases',token=manager)[1] if x['id']==order['id'])
        line=order_row['items'][0]
        self.assertEqual(api_call('POST',f"/api/admin/purchases/{order['id']}/receive",{'items':[{'line_id':line['id'],'quantity':2}]},manager)[1]['status'],'Partially Received')
        self.assertEqual(api_call('POST',f"/api/admin/purchases/{order['id']}/receive",{'items':[{'line_id':line['id'],'quantity':3}]},manager)[1]['status'],'Received')
        c=app.connect();self.assertEqual(c.execute('select quantity from inventory where id=?',(item_id,)).fetchone()[0],13);self.assertEqual(c.execute("select count(*) from inventory_transactions where purchase_order_id=?",(order['id'],)).fetchone()[0],2);c.close()

    def test_phase3_complaints_and_analytics_permissions_and_updates(self):
        manager=self.login_as('manager@smartmess.demo');student=self.login_as('student@smartmess.demo')
        self.assertEqual(api_call('GET','/api/admin/analytics',token=student)[0],403)
        _,created=api_call('POST','/api/complaints',{'category':'Hygiene','title':'Cold lunch','description':'Lunch was cold'},student)
        cid=int(created['complaint_id'].split('-')[1])
        assignees=api_call('GET','/api/admin/assignees',token=manager)[1]
        self.assertTrue(assignees)
        self.assertEqual(api_call('PUT',f'/api/complaints/{cid}',{'status':'Pending','manager_response':'We are checking this.','priority':'High','assigned_to':assignees[0]['id']},manager)[0],200)
        self.assertEqual(api_call('POST',f'/api/admin/complaints/{cid}/notes',{'body':'Kitchen review requested'},manager)[0],200)
        self.assertEqual(api_call('POST',f'/api/complaints/{cid}/responses',{'body':'It happened at lunch'},student)[0],200)
        admin_complaint=next(x for x in api_call('GET','/api/admin/complaints?priority=High',token=manager)[1] if x['id']==cid)
        self.assertEqual(admin_complaint['priority'],'High')
        self.assertTrue(any(x['visibility']=='internal' for x in admin_complaint['activity']))
        student_view=next(x for x in api_call('GET','/api/requests',token=student)[1] if x['id']==cid)
        self.assertTrue(all(x.get('body')!='Kitchen review requested' for x in student_view['activity']))
        analytics=api_call('GET','/api/admin/analytics',token=manager)[1]
        self.assertIn('students',analytics);self.assertIn('fees_collected',analytics);self.assertIn('expenses_by_category',analytics)
        self.assertTrue(api_call('GET','/api/admin/analytics.csv',token=manager)[1].startswith(b'metric,value'))

    def test_phase4_preparation_waste_demand_and_history(self):
        manager=self.login_as('manager@smartmess.demo');staff=self.login_as('staff@smartmess.demo');student=self.login_as('student@smartmess.demo')
        today=datetime.date.today().isoformat();menu=next(x for x in api_call('GET','/api/menus',token=student)[1] if x['date']==today and x['meal']=='Lunch')
        self.assertEqual(api_call('POST','/api/admin/preparations',{'menu_id':menu['id'],'food_item':'Rice','prepared_quantity':100,'expected_students':40,'actual_students':35,'remaining_quantity':4,'wasted_quantity':6,'unit':'kg','unit_cost':12},student)[0],403)
        status,prep=api_call('POST','/api/admin/preparations',{'menu_id':menu['id'],'food_item':'Rice','prepared_quantity':100,'expected_students':40,'actual_students':35,'remaining_quantity':4,'wasted_quantity':6,'unit':'kg','unit_cost':12},staff)
        self.assertEqual(status,200);self.assertEqual(prep['waste_cost'],72)
        self.assertEqual(api_call('POST','/api/admin/preparations',{'menu_id':menu['id'],'food_item':'Bad','prepared_quantity':5,'remaining_quantity':4,'wasted_quantity':3,'unit':'kg'},staff)[0],400)
        waste=api_call('GET',f"/api/admin/waste?start={today}&end={today}",token=manager)[1]
        self.assertEqual((waste['total_prepared'],waste['total_wasted'],waste['waste_percentage']),(100,6,6))
        self.assertEqual(api_call('GET',f"/api/admin/preparations/history?start={today}&end={today}",token=staff)[1][0]['preparation_id'],prep['id'])
        target=(datetime.date.today()+datetime.timedelta(days=2));historical=target-datetime.timedelta(days=7)
        c=app.connect();student_id=c.execute("select id from users where email='student@smartmess.demo'").fetchone()['id'];old_menu=c.execute("select id from menus where date=? and meal='Breakfast'",(historical.isoformat(),)).fetchone()['id'];app.record_attendance(c,student_id,old_menu,'manual');c.commit();c.close()
        demand=api_call('GET',f"/api/admin/demand?date={target.isoformat()}&serving_per_student=1.2",token=staff)
        self.assertEqual(demand[0],200);breakfast=next(x for x in demand[1]['meals'] if x['meal']=='Breakfast');self.assertGreaterEqual(breakfast['historical_samples'],1);self.assertIsNone(breakfast['prediction_low']);self.assertEqual(breakfast['serving_per_student'],1.2)
        self.assertEqual(api_call('GET','/api/admin/demand?date=bad',token=student)[0],403)

    def test_phase4_expenses_anomalies_finance_and_reports(self):
        manager=self.login_as('manager@smartmess.demo');student=self.login_as('student@smartmess.demo')
        today=datetime.date.today();c=app.connect()
        for days in range(1,6):c.execute("insert into expenses(category,amount,note,created,status,updated) values('Groceries',100,'baseline',?,'Approved',?)",((today-datetime.timedelta(days=days)).isoformat()+'T10:00:00',(today-datetime.timedelta(days=days)).isoformat()+'T10:00:00'))
        c.commit();c.close()
        pdf=b'%PDF-1.4\n% minimal test receipt';receipt='data:application/pdf;base64,'+base64.b64encode(pdf).decode()
        self.assertEqual(api_call('POST','/api/admin/expenses',{'category':'Groceries','amount':1000,'note':'Bulk invoice','receipt_data':receipt},student)[0],403)
        status,expense=api_call('POST','/api/admin/expenses',{'category':'Groceries','amount':1000,'note':'Bulk invoice','receipt_data':receipt},manager)
        self.assertEqual(status,200);self.assertEqual(api_call('GET',f"/api/admin/expenses/{expense['id']}/receipt",token=manager)[1],pdf)
        self.assertEqual(api_call('POST','/api/admin/expenses',{'category':'Groceries','amount':100,'note':'bad file','receipt_data':'data:application/pdf;base64,aGVsbG8='},manager)[0],400)
        self.assertEqual(api_call('PUT',f"/api/admin/expenses/{expense['id']}/review",{'status':'Approved'},manager)[0],200)
        rows=api_call('GET',f"/api/admin/expenses?start={today.replace(day=1).isoformat()}&end={today.isoformat()}",token=manager)[1]
        anomaly=next(x for x in rows['anomalies'] if x['expense_id']==expense['id']);self.assertIn(anomaly['severity'],('High','Medium'));self.assertIn('not a fraud finding',anomaly['reason'])
        self.assertEqual(api_call('PUT',f"/api/admin/expense-anomalies/{anomaly['id']}",{'review_status':'Reviewed'},manager)[0],200)
        self.assertEqual(api_call('GET','/api/admin/reports/expenses.csv',token=manager)[1][:3],b'id,')
        pdf_report=api_call('GET','/api/admin/reports/expenses.pdf',token=manager)[1];self.assertTrue(pdf_report.startswith(b'%PDF-'))
        self.assertEqual(api_call('GET','/api/admin/reports/financial.pdf',token=student)[0],403)
        fee=api_call('GET','/api/fees',token=student)[1]['fees'][0]
        _,failed=api_call('POST','/api/payment',{'fee_id':fee['id'],'amount':300},student)
        with patch('app.secrets.randbelow',return_value=0):api_call('POST',f"/api/payment/{failed['id']}/confirm-demo",{},student)
        _,paid=api_call('POST','/api/payment',{'fee_id':fee['id'],'amount':300},student)
        with patch('app.secrets.randbelow',return_value=1):api_call('POST',f"/api/payment/{paid['id']}/confirm-demo",{},student)
        self.assertEqual(api_call('POST','/api/refund',{'payment_id':paid['id'],'amount':50,'reason':'Test refund'},manager)[0],200)
        start=today.replace(day=1).isoformat();financial=api_call('GET',f'/api/admin/financials?start={start}&end={today.isoformat()}',token=manager)[1]
        self.assertEqual(financial['monthly_subscription_revenue'],250);self.assertGreaterEqual(financial['procurement_expenses'],1500);self.assertGreaterEqual(financial['pending_fees'],0)
        report=api_call('GET',f'/api/admin/reports/financial.csv?start={start}&end={today.isoformat()}',token=manager)[1];self.assertTrue(report.startswith(b'start,'))

    def test_password_upgrade_and_login_throttling(self):
        status,result=api_call('POST','/api/login',{'email':'admin@smartmess.demo','password':'mess123'});self.assertEqual(status,200)
        c=app.connect();stored=c.execute("select password from users where email='admin@smartmess.demo'").fetchone()[0];c.close()
        self.assertTrue(stored.startswith('pbkdf2_sha256$'));self.assertTrue(app.verify_password('mess123',stored));self.assertFalse(app.verify_password('wrong',stored))
        for _ in range(8):self.assertEqual(api_call('POST','/api/login',{'email':'admin@smartmess.demo','password':'wrong'} )[0],401)
        self.assertEqual(api_call('POST','/api/login',{'email':'admin@smartmess.demo','password':'mess123'})[0],429)

    def test_refunds_receipts_payment_failure_and_queue_lifecycle(self):
        student=self.login_as('student@smartmess.demo');manager=self.login_as('manager@smartmess.demo');staff=self.login_as('staff@smartmess.demo')
        fee=api_call('GET','/api/fees',token=student)[1]['fees'][0]
        _,failed=api_call('POST','/api/payment',{'fee_id':fee['id'],'amount':100},student)
        with patch('app.secrets.randbelow',return_value=0):
            _,result=api_call('POST',f"/api/payment/{failed['id']}/confirm-demo",{},student)
        self.assertEqual(result['status'],'Failed')
        with patch('app.secrets.randbelow',return_value=1):
            _,paid=api_call('POST','/api/payment',{'fee_id':fee['id'],'amount':200},student)
            _,result=api_call('POST',f"/api/payment/{paid['id']}/confirm-demo",{},student)
        self.assertEqual(result['status'],'Paid')
        self.assertTrue(api_call('GET',f"/api/fees/receipt/{paid['id']}",token=student)[1].startswith(b'%PDF'))
        self.assertEqual(api_call('POST','/api/refund',{'payment_id':paid['id'],'amount':50,'reason':'Duplicate entry'},student)[0],403)
        self.assertEqual(api_call('POST','/api/refund',{'payment_id':paid['id'],'amount':50,'reason':'Duplicate entry'},manager)[0],200)
        self.assertEqual(api_call('GET','/api/fees',token=student)[1]['refunds'][0]['amount'],50)
        self.assertEqual(api_call('POST','/api/admin/settings',{'live_queue':True},manager)[0],200)
        c=app.connect();menu=c.execute("select id from menus where date=? order by id limit 1",(datetime.date.today().isoformat(),)).fetchone()['id'];c.close()
        token=api_call('POST','/api/token',{'menu_id':menu},student)[1]['code']
        status,served=api_call('POST','/api/token/redeem',{'code':token},staff)
        self.assertEqual(status,200);self.assertEqual(served['status'],'In Queue')
        queue=api_call('GET','/api/service/today',token=staff)[1]['queue']
        self.assertTrue(any(x['token_id']==token for x in queue))
        qid=next(x['id'] for x in queue if x['token_id']==token)
        self.assertEqual(api_call('PUT',f'/api/queue/{qid}',{'status':'Served'},staff)[0],200)

if __name__ == '__main__':
    unittest.main()
