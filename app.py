"""SmartMess: small, dependency-free demo server with persistent SQLite data."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
import json, sqlite3, hashlib, secrets, os, datetime, math, base64, hmac, statistics, sys, getpass
import csv, io, calendar
import menu_schedule

def qr_data_uri(value):
    """Return a self-contained QR image when the optional qrcode extra is installed."""
    try:
        import qrcode, base64
        from io import BytesIO
        image=qrcode.make(value); stream=BytesIO(); image.save(stream,format='PNG')
        return 'data:image/png;base64,'+base64.b64encode(stream.getvalue()).decode('ascii')
    except ImportError: return ''

def receipt_pdf(lines):
    """Create a small valid one-page PDF receipt using only the standard library."""
    def esc(value):return str(value).encode('ascii','replace').decode().replace('\\','\\\\').replace('(','\\(').replace(')','\\)')
    commands=['BT','/F1 12 Tf','50 790 Td','16 TL']
    for line in lines:commands.extend([f'({esc(line)}) Tj','T*'])
    commands.append('ET'); stream='\n'.join(commands).encode('ascii')
    objects=[b'<< /Type /Catalog /Pages 2 0 R >>',b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>',b'<< /Length '+str(len(stream)).encode()+b' >>\nstream\n'+stream+b'\nendstream',b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    pdf=bytearray(b'%PDF-1.4\n'); offsets=[0]
    for i,obj in enumerate(objects,1):offsets.append(len(pdf));pdf.extend(f'{i} 0 obj\n'.encode()+obj+b'\nendobj\n')
    xref=len(pdf);pdf.extend(f'xref\n0 {len(offsets)}\n0000000000 65535 f \n'.encode())
    for offset in offsets[1:]:pdf.extend(f'{offset:010d} 00000 n \n'.encode())
    pdf.extend(f'trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF'.encode());return bytes(pdf)

ROOT=os.path.dirname(os.path.abspath(__file__))
DB=os.path.abspath(os.environ.get('SMARTMESS_DB') or os.path.join(ROOT,'smartmess.db'))
def demo_seed_enabled():
    return os.environ.get('SMARTMESS_SEED_DEMO','').strip().lower() in ('1','true','yes','on')
def connect():
    os.makedirs(os.path.dirname(os.path.abspath(DB)),exist_ok=True)
    c=sqlite3.connect(DB); c.row_factory=sqlite3.Row; c.execute('PRAGMA foreign_keys=ON'); return c
def init():
    c=connect(); c.executescript('''
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT, email TEXT UNIQUE, password TEXT, role TEXT, roll TEXT, department TEXT, hostel TEXT, room TEXT, active INTEGER DEFAULT 1);
    CREATE TABLE IF NOT EXISTS menus(id INTEGER PRIMARY KEY, date TEXT, meal TEXT, items TEXT, capacity INTEGER DEFAULT 200, deadline TEXT, UNIQUE(date,meal));
    CREATE TABLE IF NOT EXISTS bookings(id INTEGER PRIMARY KEY, user_id INTEGER, menu_id INTEGER, status TEXT DEFAULT 'booked', created TEXT, UNIQUE(user_id,menu_id), FOREIGN KEY(user_id) REFERENCES users(id), FOREIGN KEY(menu_id) REFERENCES menus(id));
    CREATE TABLE IF NOT EXISTS attendance(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), menu_id INTEGER NOT NULL REFERENCES menus(id), at TEXT NOT NULL, method TEXT NOT NULL, UNIQUE(user_id,menu_id));
    CREATE TABLE IF NOT EXISTS fees(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), month TEXT NOT NULL, amount REAL NOT NULL CHECK(amount>0), paid REAL NOT NULL DEFAULT 0 CHECK(paid>=0), status TEXT NOT NULL DEFAULT 'Pending', ref TEXT);
    CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), kind TEXT NOT NULL, message TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Pending', created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS notices(id INTEGER PRIMARY KEY, title TEXT, body TEXT, created TEXT);
    CREATE TABLE IF NOT EXISTS inventory(id INTEGER PRIMARY KEY, item TEXT UNIQUE, quantity REAL, unit TEXT, threshold REAL);
    CREATE TABLE IF NOT EXISTS expenses(id INTEGER PRIMARY KEY, category TEXT, amount REAL, note TEXT, created TEXT);
    CREATE TABLE IF NOT EXISTS workers(id INTEGER PRIMARY KEY, name TEXT, role TEXT, salary REAL, paid_month TEXT);
    CREATE TABLE IF NOT EXISTS tokens(id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), menu_id INTEGER NOT NULL REFERENCES menus(id), expires TEXT NOT NULL, redeemed INTEGER NOT NULL DEFAULT 0 CHECK(redeemed IN (0,1)), UNIQUE(user_id,menu_id));
    CREATE TABLE IF NOT EXISTS payments(id INTEGER PRIMARY KEY, fee_id INTEGER NOT NULL, user_id INTEGER NOT NULL, amount REAL NOT NULL, method TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Pending', reference TEXT UNIQUE, created TEXT NOT NULL, FOREIGN KEY(fee_id) REFERENCES fees(id), FOREIGN KEY(user_id) REFERENCES users(id));
    CREATE TABLE IF NOT EXISTS food_items(id INTEGER PRIMARY KEY, menu_id INTEGER REFERENCES menus(id), name TEXT NOT NULL, price REAL NOT NULL CHECK(price>=0), available INTEGER NOT NULL DEFAULT 1, ingredients TEXT DEFAULT '', dietary TEXT DEFAULT 'Veg', jain INTEGER NOT NULL DEFAULT 0, allergens TEXT DEFAULT '', vendor_id INTEGER REFERENCES users(id), category TEXT NOT NULL DEFAULT 'Menu');
    CREATE TABLE IF NOT EXISTS food_orders(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), total REAL NOT NULL, status TEXT NOT NULL DEFAULT 'Pending', payment_status TEXT NOT NULL DEFAULT 'Pending', reference TEXT UNIQUE, created TEXT NOT NULL, updated TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS food_order_items(id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES food_orders(id), item_id INTEGER NOT NULL REFERENCES food_items(id), quantity INTEGER NOT NULL CHECK(quantity>0), unit_price REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS food_payments(id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES food_orders(id), amount REAL NOT NULL, method TEXT NOT NULL, status TEXT NOT NULL, reference TEXT UNIQUE, created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS refunds(id INTEGER PRIMARY KEY, payment_id INTEGER NOT NULL REFERENCES payments(id), amount REAL NOT NULL, reason TEXT NOT NULL, manager_id INTEGER NOT NULL REFERENCES users(id), created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS service_tokens(id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), menu_id INTEGER REFERENCES menus(id), order_id INTEGER UNIQUE REFERENCES food_orders(id), expires TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Active', redeemed_by INTEGER REFERENCES users(id), created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS queue_entries(id INTEGER PRIMARY KEY, token_id TEXT NOT NULL UNIQUE REFERENCES service_tokens(id), status TEXT NOT NULL DEFAULT 'Waiting', created TEXT NOT NULL, served TEXT);
    CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS leave_details(request_id INTEGER PRIMARY KEY REFERENCES requests(id), start_date TEXT NOT NULL, end_date TEXT NOT NULL, meals TEXT NOT NULL, last_minute INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS complaint_details(request_id INTEGER PRIMARY KEY REFERENCES requests(id), category TEXT NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL, photo BLOB, manager_response TEXT DEFAULT '', resolved_at TEXT, anonymous INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS complaint_history(id INTEGER PRIMARY KEY, request_id INTEGER NOT NULL REFERENCES requests(id), status TEXT NOT NULL, manager_response TEXT DEFAULT '', changed_at TEXT NOT NULL, manager_id INTEGER REFERENCES users(id));
    CREATE TABLE IF NOT EXISTS audit_events(id INTEGER PRIMARY KEY, actor_id INTEGER REFERENCES users(id), entity TEXT NOT NULL, record_id TEXT, action TEXT NOT NULL, detail TEXT DEFAULT '', created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS worker_attendance(id INTEGER PRIMARY KEY, worker_id INTEGER NOT NULL REFERENCES workers(id), day TEXT NOT NULL, status TEXT NOT NULL, note TEXT DEFAULT '', actor_id INTEGER REFERENCES users(id), created TEXT NOT NULL, UNIQUE(worker_id,day));
    CREATE TABLE IF NOT EXISTS worker_leaves(id INTEGER PRIMARY KEY, worker_id INTEGER NOT NULL REFERENCES workers(id), start_date TEXT NOT NULL, end_date TEXT NOT NULL, reason TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Pending', reviewer_id INTEGER REFERENCES users(id), created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS worker_salary_payments(id INTEGER PRIMARY KEY, worker_id INTEGER NOT NULL REFERENCES workers(id), month TEXT NOT NULL, amount REAL NOT NULL CHECK(amount>0), method TEXT NOT NULL, reference TEXT UNIQUE, paid_at TEXT NOT NULL, actor_id INTEGER REFERENCES users(id));
    CREATE TABLE IF NOT EXISTS suppliers(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, contact TEXT DEFAULT '', email TEXT DEFAULT '', phone TEXT DEFAULT '', address TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'Active', created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS supplier_items(supplier_id INTEGER NOT NULL REFERENCES suppliers(id), item_name TEXT NOT NULL, unit TEXT DEFAULT '', last_price REAL DEFAULT 0, PRIMARY KEY(supplier_id,item_name));
    CREATE TABLE IF NOT EXISTS purchase_orders(id INTEGER PRIMARY KEY, supplier_id INTEGER NOT NULL REFERENCES suppliers(id), order_date TEXT NOT NULL, expected_delivery TEXT, status TEXT NOT NULL DEFAULT 'Draft', payment_status TEXT NOT NULL DEFAULT 'Unpaid', total REAL NOT NULL DEFAULT 0, note TEXT DEFAULT '', created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS purchase_order_items(id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES purchase_orders(id), inventory_id INTEGER REFERENCES inventory(id), item_name TEXT NOT NULL, category TEXT DEFAULT 'Raw material', unit TEXT NOT NULL, ordered_qty REAL NOT NULL CHECK(ordered_qty>0), received_qty REAL NOT NULL DEFAULT 0 CHECK(received_qty>=0), unit_price REAL NOT NULL CHECK(unit_price>=0));
    CREATE TABLE IF NOT EXISTS inventory_transactions(id INTEGER PRIMARY KEY, inventory_id INTEGER NOT NULL REFERENCES inventory(id), transaction_type TEXT NOT NULL, quantity REAL NOT NULL CHECK(quantity>0), unit_price REAL DEFAULT 0, supplier_id INTEGER REFERENCES suppliers(id), purchase_order_id INTEGER REFERENCES purchase_orders(id), actor_id INTEGER REFERENCES users(id), note TEXT DEFAULT '', created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS complaint_activity(id INTEGER PRIMARY KEY, request_id INTEGER NOT NULL REFERENCES requests(id), actor_id INTEGER REFERENCES users(id), activity_type TEXT NOT NULL, body TEXT NOT NULL, visibility TEXT NOT NULL DEFAULT 'internal', created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS meal_preparations(id INTEGER PRIMARY KEY, menu_id INTEGER NOT NULL REFERENCES menus(id), food_item TEXT NOT NULL, prepared_quantity REAL NOT NULL CHECK(prepared_quantity>=0), expected_students INTEGER NOT NULL CHECK(expected_students>=0), actual_students INTEGER NOT NULL CHECK(actual_students>=0), remaining_quantity REAL NOT NULL CHECK(remaining_quantity>=0), wasted_quantity REAL NOT NULL CHECK(wasted_quantity>=0), unit TEXT NOT NULL, unit_cost REAL NOT NULL DEFAULT 0 CHECK(unit_cost>=0), waste_cost REAL NOT NULL DEFAULT 0 CHECK(waste_cost>=0), actor_id INTEGER REFERENCES users(id), updated TEXT NOT NULL, UNIQUE(menu_id,food_item), CHECK(remaining_quantity+wasted_quantity<=prepared_quantity));
    CREATE TABLE IF NOT EXISTS meal_preparation_history(id INTEGER PRIMARY KEY, preparation_id INTEGER NOT NULL REFERENCES meal_preparations(id), prepared_quantity REAL NOT NULL, expected_students INTEGER NOT NULL, actual_students INTEGER NOT NULL, remaining_quantity REAL NOT NULL, wasted_quantity REAL NOT NULL, unit_cost REAL NOT NULL, waste_cost REAL NOT NULL, actor_id INTEGER REFERENCES users(id), created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS expense_anomalies(id INTEGER PRIMARY KEY, expense_id INTEGER NOT NULL UNIQUE REFERENCES expenses(id), historical_average REAL, difference REAL NOT NULL, z_score REAL, iqr_low REAL, iqr_high REAL, reason TEXT NOT NULL, severity TEXT NOT NULL, review_status TEXT NOT NULL DEFAULT 'Pending', calculated_at TEXT NOT NULL, reviewed_by INTEGER REFERENCES users(id), reviewed_at TEXT);
    ''')
    # Keep existing demo databases usable when the workflow tables evolve.
    for table, column, definition in [('attendance','staff_id','INTEGER'),('attendance','reason','TEXT')]:
        if column not in [r['name'] for r in c.execute(f'pragma table_info({table})')]:
            c.execute(f'alter table {table} add column {column} {definition}')
    for column,definition in [('academic_year','TEXT DEFAULT \'\''),('phone','TEXT DEFAULT \'\''),('mess_status','TEXT NOT NULL DEFAULT \'Active\'')]:
        if column not in [r['name'] for r in c.execute('pragma table_info(users)')]:c.execute(f'alter table users add column {column} {definition}')
    for column,definition in [('expires','TEXT'),('audience','TEXT NOT NULL DEFAULT \'All\''),('status','TEXT NOT NULL DEFAULT \'Published\'')]:
        if column not in [r['name'] for r in c.execute('pragma table_info(notices)')]:c.execute(f'alter table notices add column {column} {definition}')
    if 'token_status' not in [r['name'] for r in c.execute('pragma table_info(tokens)')]:c.execute("alter table tokens add column token_status TEXT NOT NULL DEFAULT 'Active'")
    if 'anonymous' not in [r['name'] for r in c.execute('pragma table_info(complaint_details)')]:c.execute('alter table complaint_details add column anonymous INTEGER NOT NULL DEFAULT 0')
    for column,definition in [('assigned_to','INTEGER REFERENCES users(id)'),('priority','TEXT NOT NULL DEFAULT \'Normal\'')]:
        if column not in [r['name'] for r in c.execute('pragma table_info(complaint_details)')]:c.execute(f'alter table complaint_details add column {column} {definition}')
    for column,definition in [('category','TEXT NOT NULL DEFAULT \'Raw material\''),('minimum_stock','REAL DEFAULT 0'),('purchase_price','REAL DEFAULT 0'),('supplier_id','INTEGER REFERENCES suppliers(id)'),('expiry_date','TEXT'),('storage_location','TEXT DEFAULT \'\'')]:
        if column not in [r['name'] for r in c.execute('pragma table_info(inventory)')]:c.execute(f'alter table inventory add column {column} {definition}')
    for column,definition in [('worker_code','TEXT'),('contact','TEXT DEFAULT \'\''),('joined','TEXT'),('status','TEXT NOT NULL DEFAULT \'Active\'')]:
        if column not in [r['name'] for r in c.execute('pragma table_info(workers)')]:c.execute(f'alter table workers add column {column} {definition}')
    for column,definition in [('status',"TEXT NOT NULL DEFAULT 'Approved'"),('receipt','BLOB'),('receipt_type','TEXT'),('approved_by','INTEGER REFERENCES users(id)'),('reviewed_at','TEXT'),('updated','TEXT')]:
        if column not in [r['name'] for r in c.execute('pragma table_info(expenses)')]:c.execute(f'alter table expenses add column {column} {definition}')
    c.execute('update expenses set updated=created where updated is null')
    c.execute("update inventory set minimum_stock=coalesce(threshold,0) where minimum_stock is null")
    c.execute("update workers set worker_code='WK-'||printf('%04d',id),status='Active' where worker_code is null or worker_code=''")
    if 'order_type' not in [r['name'] for r in c.execute('pragma table_info(food_orders)')]:c.execute("alter table food_orders add column order_type TEXT NOT NULL DEFAULT 'FoodCourt'")
    c.execute("insert or ignore into settings(key,value) values('live_queue','false')")
    c.execute("insert or ignore into settings(key,value) values('anonymous_feedback','false')")
    c.execute("insert or ignore into settings(key,value) values('default_capacity','180')")
    c.execute("insert or ignore into settings(key,value) values('booking_deadline_hours','12')")
    c.execute('create unique index if not exists idx_service_student_menu on service_tokens(user_id,menu_id) where menu_id is not null')
    c.execute('create unique index if not exists idx_fee_student_month on fees(user_id,month)')
    c.execute('create unique index if not exists idx_user_roll on users(roll) where roll is not null and roll<>\'\'')
    c.execute('create index if not exists idx_attendance_menu on attendance(menu_id)')
    c.execute('create index if not exists idx_bookings_menu_status on bookings(menu_id,status)')
    c.execute('create index if not exists idx_expenses_category_date on expenses(category,created)')
    c.execute('create index if not exists idx_preparations_menu on meal_preparations(menu_id)')
    menu_schedule.ensure_schema(c)
    c.execute('pragma user_version=8')
    # Triggers add relationship checks to pre-existing demo tables without dropping user data.
    for name,table,condition in [
        ('attendance_user_fk','attendance','NOT EXISTS(SELECT 1 FROM users WHERE id=NEW.user_id)'),
        ('attendance_menu_fk','attendance','NOT EXISTS(SELECT 1 FROM menus WHERE id=NEW.menu_id)'),
        ('requests_user_fk','requests','NOT EXISTS(SELECT 1 FROM users WHERE id=NEW.user_id)'),
        ('tokens_user_fk','tokens','NOT EXISTS(SELECT 1 FROM users WHERE id=NEW.user_id)'),
        ('tokens_menu_fk','tokens','NOT EXISTS(SELECT 1 FROM menus WHERE id=NEW.menu_id)'),
        ('fees_user_fk','fees','NOT EXISTS(SELECT 1 FROM users WHERE id=NEW.user_id)'),
    ]:
        c.execute(f'''CREATE TRIGGER IF NOT EXISTS {name} BEFORE INSERT ON {table}
            WHEN {condition} BEGIN SELECT RAISE(ABORT,'related record does not exist'); END''')
    for name,table,column,condition in [
        ('attendance_user_fk','attendance','user_id','NOT EXISTS(SELECT 1 FROM users WHERE id=NEW.user_id)'),
        ('attendance_menu_fk','attendance','menu_id','NOT EXISTS(SELECT 1 FROM menus WHERE id=NEW.menu_id)'),
        ('requests_user_fk','requests','user_id','NOT EXISTS(SELECT 1 FROM users WHERE id=NEW.user_id)'),
        ('tokens_user_fk','tokens','user_id','NOT EXISTS(SELECT 1 FROM users WHERE id=NEW.user_id)'),
        ('tokens_menu_fk','tokens','menu_id','NOT EXISTS(SELECT 1 FROM menus WHERE id=NEW.menu_id)'),
        ('fees_user_fk','fees','user_id','NOT EXISTS(SELECT 1 FROM users WHERE id=NEW.user_id)'),
    ]:
        c.execute(f'''CREATE TRIGGER IF NOT EXISTS {name}_update BEFORE UPDATE OF {column} ON {table}
            WHEN {condition} BEGIN SELECT RAISE(ABORT,'related record does not exist'); END''')
    c.execute('''CREATE TRIGGER IF NOT EXISTS fees_amount_update BEFORE UPDATE OF amount,paid ON fees
        WHEN NEW.amount<=0 OR NEW.paid<0 OR NEW.paid>NEW.amount BEGIN SELECT RAISE(ABORT,'fee amount and paid balance must be valid'); END''')
    c.execute('''CREATE TRIGGER IF NOT EXISTS fees_amount_insert BEFORE INSERT ON fees
        WHEN NEW.amount<=0 OR NEW.paid<0 OR NEW.paid>NEW.amount BEGIN SELECT RAISE(ABORT,'fee amount and paid balance must be valid'); END''')
    c.execute('''CREATE TRIGGER IF NOT EXISTS inventory_nonnegative BEFORE UPDATE OF quantity ON inventory
        WHEN NEW.quantity<0 BEGIN SELECT RAISE(ABORT,'inventory cannot be negative'); END''')
    c.execute('''CREATE TRIGGER IF NOT EXISTS expense_positive BEFORE INSERT ON expenses
        WHEN NEW.amount<=0 BEGIN SELECT RAISE(ABORT,'expense amount must be positive'); END''')
    c.execute('''CREATE TRIGGER IF NOT EXISTS users_restrict_delete BEFORE DELETE ON users
        WHEN EXISTS(SELECT 1 FROM bookings WHERE user_id=OLD.id) OR EXISTS(SELECT 1 FROM attendance WHERE user_id=OLD.id)
        OR EXISTS(SELECT 1 FROM fees WHERE user_id=OLD.id) OR EXISTS(SELECT 1 FROM requests WHERE user_id=OLD.id)
        OR EXISTS(SELECT 1 FROM tokens WHERE user_id=OLD.id) OR EXISTS(SELECT 1 FROM payments WHERE user_id=OLD.id)
        BEGIN SELECT RAISE(ABORT,'student account has related records'); END''')
    c.execute('''CREATE TRIGGER IF NOT EXISTS menus_restrict_delete BEFORE DELETE ON menus
        WHEN EXISTS(SELECT 1 FROM bookings WHERE menu_id=OLD.id) OR EXISTS(SELECT 1 FROM attendance WHERE menu_id=OLD.id)
        OR EXISTS(SELECT 1 FROM tokens WHERE menu_id=OLD.id)
        BEGIN SELECT RAISE(ABORT,'meal has related records'); END''')
    c.execute('''CREATE TRIGGER IF NOT EXISTS fees_restrict_delete BEFORE DELETE ON fees
        WHEN EXISTS(SELECT 1 FROM payments WHERE fee_id=OLD.id)
        BEGIN SELECT RAISE(ABORT,'fee has payment records'); END''')
    if not c.execute('select count(*) from users').fetchone()[0] and demo_seed_enabled():
        def pw(x): return hashlib.pbkdf2_hmac('sha256',x.encode(),b'smartmess-demo',120000).hex()
        for name,email,role,roll in [('Aarav Sharma','student@smartmess.demo','student','CS2024001'),('Priya Mehta','manager@smartmess.demo','manager',''),('Rohan Das','staff@smartmess.demo','staff',''),('System Admin','admin@smartmess.demo','admin','')]: c.execute('insert into users(name,email,password,role,roll,department,hostel,room) values(?,?,?,?,?,?,?,?)',(name,email,pw('mess123'),role,roll,'Computer Science','Tagore Hall','A-204'))
        today=datetime.date.today()
        meals={'Breakfast':'Poha, boiled eggs, tea','Lunch':'Dal tadka, rice, roti, seasonal vegetables','Snacks':'Fruit and chai','Dinner':'Paneer curry, rice, salad'}
        for n in range(-10,15):
            meal_day=today+datetime.timedelta(days=n); d=meal_day.isoformat()
            cutoff=datetime.datetime.combine(meal_day-datetime.timedelta(days=1),datetime.time(20,0))
            for meal,items in meals.items(): c.execute('insert or ignore into menus(date,meal,items,capacity,deadline) values(?,?,?,?,?)',(d,meal,items,180,cutoff.isoformat()))
        for i in range(1,55): c.execute('insert into users(name,email,password,role,roll,department,hostel,room) values(?,?,?,?,?,?,?,?)',(f'Demo Student {i:02}',f'student{i}@smartmess.demo',pw('mess123'),'student',f'DEMO{i:04}', ['Computer Science','Mechanical','Civil','Electrical'][i%4],'Tagore Hall',f'{100+i//2}'))
        month=today.strftime('%Y-%m')
        c.execute("insert into fees(user_id,month,amount,status) values(1,?,3500,'Pending')",(month,))
        for student in c.execute("select id from users where role='student' and id<>1").fetchall():
            c.execute("insert into fees(user_id,month,amount,status) values(?,?,3500,'Pending')",(student['id'],month))
        for item,q,unit,threshold in [('Rice',125,'kg',30),('Wheat flour',80,'kg',20),('Lentils',42,'kg',12),('Cooking oil',18,'L',10),('Onions',22,'kg',15)]: c.execute('insert into inventory(item,quantity,unit,threshold) values(?,?,?,?)',(item,q,unit,threshold))
        for title,body in [('Welcome to SmartMess','Explore the menu and reserve your meals before the daily cutoff.'),('Kitchen update','Please bring your reusable water bottle to the dining hall.')]: c.execute('insert into notices(title,body,created) values(?,?,?)',(title,body,datetime.datetime.now().isoformat()))
        c.execute("insert into workers(name,role,salary,paid_month) values('Kiran Patel','Cook',18000,'2026-11')")
        c.commit()
    month=datetime.date.today().strftime('%Y-%m')
    for student in c.execute("select id from users where role='student'").fetchall():
        c.execute("insert into fees(user_id,month,amount,status) select ?,?,3500,'Pending' where not exists (select 1 from fees where user_id=? and month=?)",(student['id'],month,student['id'],month))
    c.execute("update users set academic_year=case when academic_year='' then '2024' else academic_year end, phone=case when phone='' then '9000000000' else phone end where role='student'")
    if demo_seed_enabled() and not c.execute('select count(*) from food_items').fetchone()[0]:
        tomorrow=(datetime.date.today()+datetime.timedelta(days=1)).isoformat()
        lunch=c.execute("select id from menus where date=? and meal='Lunch'",(tomorrow,)).fetchone()
        for name,price,ingredients,diet,category,menu_id in [('Paneer roll',90,'Paneer, whole wheat wrap, onion','Veg','Food Court',None),('Fruit bowl',60,'Seasonal fruit','Vegan','Food Court',None),('Jain thali',120,'Rice, dal, Jain vegetables','Jain','Food Court',None),('Masala dosa',80,'Rice batter, potato, spices','Veg','Menu',lunch['id'] if lunch else None)]:
            c.execute('insert into food_items(menu_id,name,price,available,ingredients,dietary,jain,allergens,vendor_id,category) values(?,?,?,1,?,?,?,\'Dairy, gluten may be present\',3,?)',(menu_id,name,price,ingredients,diet,int(diet=='Jain'),category))
    c.commit(); c.close()
SESSIONS={}; SESSION_TTL=datetime.timedelta(hours=8)
LOGIN_FAILURES={}
def hashed(p):
    if not isinstance(p,str) or len(p)>1024:return ''
    salt=secrets.token_bytes(16);rounds=260000
    digest=hashlib.pbkdf2_hmac('sha256',p.encode(),salt,rounds).hex()
    return f'pbkdf2_sha256${rounds}${salt.hex()}${digest}'
def verify_password(password,stored):
    if not isinstance(password,str) or not isinstance(stored,str):return False
    try:
        if stored.startswith('pbkdf2_sha256$'):
            algo,rounds,salt,digest=stored.split('$',3)
            rounds=int(rounds);salt_bytes=bytes.fromhex(salt)
            if not 100000<=rounds<=1000000 or len(salt_bytes)<16:return False
            actual=hashlib.pbkdf2_hmac('sha256',password.encode(),salt_bytes,rounds).hex()
        else:
            # Existing seeded records use this legacy format. Successful login upgrades it.
            digest=stored;actual=hashlib.pbkdf2_hmac('sha256',password.encode(),b'smartmess-demo',120000).hex()
        return hmac.compare_digest(actual,digest)
    except (ValueError,TypeError):return False
def out(row): return dict(row) if row else None
def audit(c,actor_id,entity,record_id,action,detail=''):
    c.execute('insert into audit_events(actor_id,entity,record_id,action,detail,created) values(?,?,?,?,?,?)',
        (actor_id,entity,str(record_id) if record_id is not None else None,action,str(detail)[:1000],datetime.datetime.now().isoformat()))

def expense_anomaly(c,expense):
    """Compare one expense with prior approved records in its category; this flags review only."""
    row=dict(expense);history=[float(x[0]) for x in c.execute("select amount from expenses where category=? and status='Approved' and created<? order by created desc limit 180",(row['category'],row['created']))]
    current=float(row['amount']);average=statistics.mean(history) if history else None;difference=current-average if average is not None else current
    z=(current-average)/statistics.stdev(history) if len(history)>=2 and statistics.stdev(history)>0 else None
    low=high=None;outlier_iqr=False
    if len(history)>=5:
        ordered=sorted(history)
        def quantile(q):
            pos=(len(ordered)-1)*q;lo=math.floor(pos);hi=math.ceil(pos)
            return ordered[lo]+(ordered[hi]-ordered[lo])*(pos-lo)
        q1,q3=quantile(.25),quantile(.75);spread=q3-q1;low=q1-1.5*spread;high=q3+1.5*spread;outlier_iqr=current<low or current>high
    flagged=(z is not None and abs(z)>=2.5) or outlier_iqr
    if len(history)<5:reason=f'Insufficient baseline ({len(history)} prior approved {row["category"]} expenses; 5 required). Not flagged automatically.';severity='Insufficient data'
    elif flagged:
        causes=[]
        if z is not None and abs(z)>=2.5:causes.append(f'z-score {z:.2f} exceeds the 2.5 review threshold')
        if outlier_iqr:causes.append(f'amount is outside the historical IQR range ₹{low:.2f}–₹{high:.2f}')
        reason='Unusual amount for human review: '+'; '.join(causes)+'. This is not a fraud finding.';severity='High' if (z is not None and abs(z)>=3.5) else 'Medium'
    else:reason='Within historical comparison range; no unusual amount rule was met.';severity='None'
    old=c.execute('select review_status,reviewed_by,reviewed_at from expense_anomalies where expense_id=?',(row['id'],)).fetchone()
    review=old['review_status'] if old else ('Pending' if flagged else 'Not flagged')
    reviewed_by=old['reviewed_by'] if old else None;reviewed_at=old['reviewed_at'] if old else None
    c.execute('''insert into expense_anomalies(expense_id,historical_average,difference,z_score,iqr_low,iqr_high,reason,severity,review_status,calculated_at,reviewed_by,reviewed_at)
      values(?,?,?,?,?,?,?,?,?,?,?,?) on conflict(expense_id) do update set historical_average=excluded.historical_average,difference=excluded.difference,z_score=excluded.z_score,iqr_low=excluded.iqr_low,iqr_high=excluded.iqr_high,reason=excluded.reason,severity=excluded.severity,calculated_at=excluded.calculated_at''',
      (row['id'],average, difference,z,low,high,reason,severity,review,datetime.datetime.now().isoformat(),reviewed_by,reviewed_at))
    return dict(c.execute('select a.*,e.category,e.amount current_amount,e.created expense_date,e.status expense_status,e.note from expense_anomalies a join expenses e on e.id=a.expense_id where a.expense_id=?',(row['id'],)).fetchone())

def financial_summary(c,start,end):
    paid_fees=float(c.execute("select coalesce(sum(amount),0) from payments where status in ('Paid','Partially Refunded','Refunded') and substr(created,1,10) between ? and ?",(start,end)).fetchone()[0])
    refunds=float(c.execute('select coalesce(sum(amount),0) from refunds where substr(created,1,10) between ? and ?',(start,end)).fetchone()[0])
    food_sales=float(c.execute("select coalesce(sum(amount),0) from food_payments where status='Paid' and substr(created,1,10) between ? and ?",(start,end)).fetchone()[0])
    pending=float(c.execute('select coalesce(sum(max(0,amount-paid)),0) from fees').fetchone()[0])
    proc_categories=('Groceries','Vegetables','Dairy','Procurement','Purchase')
    proc=float(c.execute("select coalesce(sum(amount),0) from expenses where status='Approved' and category in (?,?,?,?,?) and substr(created,1,10) between ? and ?",(*proc_categories,start,end)).fetchone()[0])
    operational=float(c.execute("select coalesce(sum(amount),0) from expenses where status='Approved' and category not in (?,?,?,?,?,'Salaries','Salary') and substr(created,1,10) between ? and ?",(*proc_categories,start,end)).fetchone()[0])
    salaries=float(c.execute('select coalesce(sum(amount),0) from worker_salary_payments where substr(paid_at,1,10) between ? and ?',(start,end)).fetchone()[0])
    meals=int(c.execute('select count(*) from attendance a join menus m on m.id=a.menu_id where m.date between ? and ?',(start,end)).fetchone()[0])+int(c.execute("select count(*) from food_orders o where o.status='Served' and o.payment_status='Paid' and substr(o.updated,1,10) between ? and ?",(start,end)).fetchone()[0])
    total=proc+operational+salaries;revenue=paid_fees-refunds+food_sales
    monthly={}
    def add(series,key,field,amount):
        bucket=series.setdefault(key,{'month':key,'subscription_revenue':0,'food_court_sales':0,'refunds':0,'procurement_expenses':0,'salary_expenses':0,'operational_expenses':0})
        bucket[field]+=float(amount or 0)
    for r in c.execute("select substr(created,1,7) month,sum(amount) total from payments where status in ('Paid','Partially Refunded','Refunded') and substr(created,1,10) between ? and ? group by substr(created,1,7)",(start,end)):add(monthly,r['month'],'subscription_revenue',r['total'])
    for r in c.execute('select substr(created,1,7) month,sum(amount) total from refunds where substr(created,1,10) between ? and ? group by substr(created,1,7)',(start,end)):add(monthly,r['month'],'refunds',r['total'])
    for r in c.execute("select substr(created,1,7) month,sum(amount) total from food_payments where status='Paid' and substr(created,1,10) between ? and ? group by substr(created,1,7)",(start,end)):add(monthly,r['month'],'food_court_sales',r['total'])
    for r in c.execute("select substr(created,1,7) month,category,sum(amount) total from expenses where status='Approved' and substr(created,1,10) between ? and ? group by substr(created,1,7),category",(start,end)):
        field='procurement_expenses' if r['category'] in proc_categories else 'operational_expenses' if r['category'] not in ('Salaries','Salary') else None
        if field:add(monthly,r['month'],field,r['total'])
    for r in c.execute('select substr(paid_at,1,7) month,sum(amount) total from worker_salary_payments where substr(paid_at,1,10) between ? and ? group by substr(paid_at,1,7)',(start,end)):add(monthly,r['month'],'salary_expenses',r['total'])
    trends=[]
    for key,b in sorted(monthly.items()):
        b['collected_revenue']=b['subscription_revenue']-b['refunds']+b['food_court_sales'];b['total_expenses']=b['procurement_expenses']+b['salary_expenses']+b['operational_expenses'];b['net_balance']=b['collected_revenue']-b['total_expenses'];trends.append(b)
    return {'start':start,'end':end,'monthly_subscription_revenue':round(paid_fees-refunds,2),'food_court_sales':round(food_sales,2),'collected_revenue':round(revenue,2),'pending_fees':round(pending,2),'refunds':round(refunds,2),'procurement_expenses':round(proc,2),'salary_expenses':round(salaries,2),'operational_expenses':round(operational,2),'total_expenses':round(total,2),'net_operational_balance':round(revenue-total,2),'meals_served':meals,'cost_per_meal':round(total/meals,2) if meals else 0,'trends':trends}

def safe_range(args):
    today=datetime.date.today();start=args.get('start',[today.replace(day=1).isoformat()])[0];end=args.get('end',[today.isoformat()])[0]
    try:start_date=datetime.date.fromisoformat(start);end_date=datetime.date.fromisoformat(end)
    except (ValueError,TypeError):raise ValueError('Use ISO dates YYYY-MM-DD for report filters')
    if start_date>end_date:raise ValueError('Start date must be before end date')
    return start,end

def decode_receipt(value):
    if not value:return None,None
    if not isinstance(value,str) or ',' not in value:raise ValueError('Receipt must be a PNG, JPEG or PDF data URL')
    header,payload=value.split(',',1);mime=header[5:].split(';',1)[0].lower()
    if mime not in ('image/png','image/jpeg','application/pdf'):raise ValueError('Receipt file type must be PNG, JPEG or PDF')
    raw=base64.b64decode(payload,validate=True)
    if not raw or len(raw)>1_000_000:raise ValueError('Receipt must be under 1 MB')
    valid=(mime=='image/png' and raw.startswith(b'\x89PNG\r\n\x1a\n')) or (mime=='image/jpeg' and raw.startswith(b'\xff\xd8\xff')) or (mime=='application/pdf' and raw.startswith(b'%PDF-'))
    if not valid:raise ValueError('Receipt content does not match its file type')
    return raw,mime

def report_pdf(title,rows,generated):
    def clean(s):return str(s if s is not None else '').encode('ascii','replace').decode('ascii').replace('\\','\\\\').replace('(','\\(').replace(')','\\)')
    lines=[title,f'Generated: {generated}',f'Rows: {len(rows)}']
    if rows:
        keys=[k for k in rows[0] if any(word in k.lower() for word in ('amount','total','quantity','wasted','prepared','received','revenue','expense','refund','balance','attendance','booked','demand','loss')) and k.lower()!='id'];totals=[]
        for key in keys:
            try:totals.append(f'{key}={sum(float(row.get(key) or 0) for row in rows):.2f}')
            except (ValueError,TypeError):pass
        lines.append('Totals: '+', '.join(totals)[:500] if totals else 'Totals: see detail rows')
    lines.append('')
    for row in rows:
        lines.append(' | '.join(f'{k}: {v}' for k,v in row.items())[:130])
    if not rows:lines.append('No records matched this report filter.')
    pages=[lines[i:i+55] for i in range(0,len(lines),55)] or [[]];objects=[b'<< /Type /Catalog /Pages 2 0 R >>',None,b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>'];page_ids=[]
    for page_lines in pages:
        page_id=len(objects)+1;stream_id=page_id+1;page_ids.append(page_id)
        commands=['BT','/F1 9 Tf','40 800 Td','12 TL']
        for line in page_lines:commands.extend([f'({clean(line)}) Tj','T*'])
        commands.append('ET');stream='\n'.join(commands).encode('ascii');objects.extend([f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Resources << /Font << /F1 3 0 R >> >> /Contents {stream_id} 0 R >>'.encode(),b'<< /Length '+str(len(stream)).encode()+b' >>\nstream\n'+stream+b'\nendstream'])
    objects[1]=('<< /Type /Pages /Kids ['+' '.join(f'{pid} 0 R' for pid in page_ids)+f'] /Count {len(page_ids)} >>').encode();pdf=bytearray(b'%PDF-1.4\n');offsets=[0]
    for idx,obj in enumerate(objects,1):offsets.append(len(pdf));pdf.extend(f'{idx} 0 obj\n'.encode()+obj+b'\nendobj\n')
    xref=len(pdf);pdf.extend(f'xref\n0 {len(offsets)}\n0000000000 65535 f \n'.encode())
    for offset in offsets[1:]:pdf.extend(f'{offset:010d} 00000 n \n'.encode())
    pdf.extend(f'trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF'.encode());return bytes(pdf)

def parse_local_datetime(value):
    if isinstance(value,str) and value.endswith('Z'):value=value[:-1]+'+00:00'
    result=datetime.datetime.fromisoformat(value)
    if result.tzinfo is not None:return result.astimezone().replace(tzinfo=None)
    return result

def create_booking(c,user_id,menu_id,now=None):
    now=now or datetime.datetime.now(); c.execute('begin immediate')
    try:
        menu=c.execute('select * from menus where id=?',(menu_id,)).fetchone()
        if not menu or menu['archived']: raise ValueError('Meal not found or no longer published')
        if menu['date']<now.date().isoformat() or parse_local_datetime(menu['deadline'])<now:
            raise ValueError('Booking deadline has passed')
        prior=c.execute('select id,status from bookings where user_id=? and menu_id=?',(user_id,menu_id)).fetchone()
        if prior and prior['status']=='booked':raise sqlite3.IntegrityError('booking already active')
        count=c.execute("select count(*) from bookings where menu_id=? and status='booked'",(menu_id,)).fetchone()[0]
        if count>=menu['capacity']: raise ValueError('Meal is full')
        if prior:
            c.execute("update bookings set status='booked',created=? where id=?",(now.isoformat(),prior['id'])); booking_id=prior['id']
        else:
            booking_id=c.execute('insert into bookings(user_id,menu_id,created) values(?,?,?)',(user_id,menu_id,now.isoformat())).lastrowid
        c.commit(); return booking_id
    except Exception:
        c.rollback(); raise

def update_inventory(c,item_id,delta,actor_id=None):
    if not math.isfinite(delta) or delta==0: raise ValueError('Enter a finite, non-zero stock change')
    cur=c.execute('update inventory set quantity=quantity+? where id=? and quantity+?>=0',(delta,item_id,delta))
    if cur.rowcount!=1: c.rollback(); raise ValueError('Stock item not found or the change would make stock negative')
    c.execute("insert into inventory_transactions(inventory_id,transaction_type,quantity,actor_id,note,created) values(?, 'Adjustment', ?, ?, 'Legacy stock adjustment', ?)",(item_id,abs(delta),actor_id,datetime.datetime.now().isoformat()))
    c.commit()

def simulate_demo_payment(c,payment_id,user_id,roll=0):
    """Server-side payment simulator: outcome is generated here, never trusted from the browser."""
    c.execute('begin immediate')
    try:
        p=c.execute('select * from payments where id=? and user_id=?',(payment_id,user_id)).fetchone()
        if not p:raise ValueError('Payment not found')
        if p['status']!='Pending':raise ValueError('Only pending demo payments can be processed')
        if roll%2==0:
            c.execute("update payments set status='Failed' where id=? and status='Pending'",(payment_id,));c.commit()
            return c.execute('select * from payments where id=?',(payment_id,)).fetchone()
        c.execute("update payments set status='Paid' where id=? and status='Pending'",(payment_id,))
        updated=c.execute("update fees set paid=paid+?,status=case when paid+?>=amount then 'Paid' else 'Partially Paid' end,ref=? where id=? and paid+?<=amount",(p['amount'],p['amount'],p['reference'],p['fee_id'],p['amount']))
        if updated.rowcount!=1:raise ValueError('Fee balance changed; refresh and retry')
        c.commit();return c.execute('select * from payments where id=?',(payment_id,)).fetchone()
    except Exception:c.rollback();raise

def create_refund(c,payment_id,manager_id,amount,reason):
    amount=round(amount,2)
    if not math.isfinite(amount) or amount<=0 or not reason.strip():raise ValueError('Refund needs a positive amount and reason')
    c.execute('begin immediate')
    try:
        p=c.execute("select * from payments where id=? and status in ('Paid','Partially Refunded')",(payment_id,)).fetchone()
        if not p:raise ValueError('Paid payment not found')
        already=c.execute('select coalesce(sum(amount),0) from refunds where payment_id=?',(payment_id,)).fetchone()[0]
        if amount>p['amount']-already:raise ValueError('Refund exceeds the unrefunded payment balance')
        c.execute('insert into refunds(payment_id,amount,reason,manager_id,created) values(?,?,?,?,?)',(payment_id,amount,reason.strip(),manager_id,datetime.datetime.now().isoformat()))
        c.execute("update payments set status=? where id=?",('Refunded' if amount+already>=p['amount'] else 'Partially Refunded',payment_id))
        c.execute("update fees set paid=max(0,paid-?),status=case when paid-?>=amount then 'Paid' when paid-?>0 then 'Partially Paid' else 'Pending' end where id=?",(amount,amount,amount,p['fee_id']))
        c.commit();return True
    except Exception:c.rollback();raise

def issue_order_token(c,user_id,order_id,expires):
    code=secrets.token_urlsafe(24);now=datetime.datetime.now().isoformat()
    c.execute("insert into service_tokens(id,user_id,order_id,expires,status,created) values(?,?,?,?,'Active',?)",(code,user_id,order_id,expires,now))
    return code

def process_food_payment(c,order_id,user_id,success):
    c.execute('begin immediate')
    try:
        order=c.execute('select * from food_orders where id=? and user_id=?',(order_id,user_id)).fetchone()
        if not order:raise ValueError('Order not found')
        if order['payment_status']=='Paid':raise ValueError('Order is already paid')
        if order['status']=='Cancelled':raise ValueError('Cancelled order cannot be paid')
        ref='FC-'+secrets.token_hex(5).upper();status='Paid' if success else 'Failed';now=datetime.datetime.now().isoformat()
        c.execute('insert into food_payments(order_id,amount,method,status,reference,created) values(?, ?,\'Demo payment\',?,?,?)',(order_id,order['total'],status,ref,now))
        c.execute('update food_orders set payment_status=?,reference=?,status=?,updated=? where id=?',(status,ref,'Confirmed' if success else 'Pending',now,order_id))
        code=None
        if success:code=issue_order_token(c,user_id,order_id,(datetime.datetime.now()+datetime.timedelta(hours=3)).isoformat())
        c.commit();return {'status':status,'reference':ref,'token':code}
    except Exception:c.rollback();raise

def create_demo_payment(c,fee_id,user_id,amount,now=None):
    if not math.isfinite(amount):raise ValueError('Payment must be finite')
    amount=round(amount,2); now=now or datetime.datetime.now().isoformat(); c.execute('begin immediate')
    try:
        fee=c.execute('select * from fees where id=? and user_id=?',(fee_id,user_id)).fetchone()
        if not fee:raise ValueError('Fee record not found')
        pending=c.execute("select coalesce(sum(amount),0) from payments where fee_id=? and status='Pending'",(fee_id,)).fetchone()[0]
        due=round(fee['amount']-fee['paid']-pending,2)
        if amount<=0 or amount>due:raise ValueError('Payment must be greater than zero and no more than the remaining amount due')
        reference='DEMO-'+secrets.token_hex(6).upper()
        cur=c.execute("insert into payments(fee_id,user_id,amount,method,status,reference,created) values(?,?,?,'Demo payment','Pending',?,?)",(fee_id,user_id,amount,reference,now))
        c.commit(); return c.execute('select * from payments where id=?',(cur.lastrowid,)).fetchone()
    except Exception:
        c.rollback(); raise

def record_attendance(c, user_id, menu_id, method, staff_id=None, reason=None):
    """Insert attendance once; callers translate integrity failures into conflicts."""
    return c.execute('insert into attendance(user_id,menu_id,at,method,staff_id,reason) values(?,?,?,?,?,?)',
        (user_id,menu_id,datetime.datetime.now().isoformat(),method,staff_id,reason)).lastrowid

def issue_meal_token(c, user_id, menu_id, now=None):
    now=now or datetime.datetime.now(); menu=c.execute('select * from menus where id=?',(menu_id,)).fetchone()
    if not menu or menu['date'] != now.date().isoformat(): raise ValueError('Tokens are available only for today’s meals')
    if c.execute('select 1 from attendance where user_id=? and menu_id=?',(user_id,menu_id)).fetchone(): raise ValueError('Attendance is already recorded for this meal')
    student=c.execute("select active,mess_status from users where id=? and role='student'",(user_id,)).fetchone()
    if not student or not student['active'] or student['mess_status']!='Active':raise ValueError('Student is not eligible for mess meals')
    code=secrets.token_urlsafe(24); expiry=now+datetime.timedelta(minutes=20)
    c.execute('''insert into tokens(id,user_id,menu_id,expires,redeemed) values(?,?,?,?,0)
        on conflict(user_id,menu_id) do update set id=excluded.id,expires=excluded.expires,redeemed=0''',
        (code,user_id,menu_id,expiry.isoformat()))
    c.execute("insert into service_tokens(id,user_id,menu_id,expires,status,created) values(?,?,?,?,'Active',?) on conflict(user_id,menu_id) where menu_id is not null do update set id=excluded.id,expires=excluded.expires,status='Active',redeemed_by=null,created=excluded.created",
        (code,user_id,menu_id,expiry.isoformat(),now.isoformat()))
    return {'code':code,'menu_id':menu_id,'meal':menu['meal'],'date':menu['date'],'expires':expiry.isoformat()}

def redeem_meal_token(c, code, staff_id):
    now=datetime.datetime.now().isoformat()
    c.execute('begin immediate')
    row=c.execute('select st.*,m.date,u.active,u.mess_status,o.payment_status from service_tokens st left join menus m on m.id=st.menu_id join users u on u.id=st.user_id left join food_orders o on o.id=st.order_id where st.id=?',(code,)).fetchone()
    if not row: c.rollback(); raise ValueError('Token is invalid')
    if not row['active'] or (row['menu_id'] is not None and row['mess_status']!='Active'):c.rollback();raise ValueError('Unauthorized student')
    if row['expires'] < now: c.rollback(); raise ValueError('Token has expired')
    if row['status']!='Active': c.rollback(); raise ValueError('Token has already been redeemed')
    if row['order_id'] is not None:
        if row['payment_status']!='Paid':c.rollback();raise ValueError('Food order payment is not verified')
        state='In Queue' if c.execute("select value from settings where key='live_queue'").fetchone()[0]=='true' else 'Served'
        c.execute("update service_tokens set status=?,redeemed_by=? where id=? and status='Active'",(state,staff_id,code))
        c.execute('update food_orders set status=?,updated=? where id=?',('Confirmed' if state=='In Queue' else 'Served',datetime.datetime.now().isoformat(),row['order_id']))
        if state=='In Queue':c.execute("insert or ignore into queue_entries(token_id,status,created) values(?,'Waiting',?)",(code,now))
        c.commit();return {'ok':True,'student_id':row['user_id'],'order_id':row['order_id'],'status':state}
    if row['date'] != datetime.date.today().isoformat(): c.rollback(); raise ValueError('Token is for a different meal date')
    try: record_attendance(c,row['user_id'],row['menu_id'],'token',staff_id)
    except sqlite3.IntegrityError: c.rollback(); raise ValueError('Attendance already exists for this meal')
    cur=c.execute("update service_tokens set status='Redeemed',redeemed_by=? where id=? and status='Active'",(staff_id,code))
    c.execute('update tokens set redeemed=1,token_status=\'Redeemed\' where id=?',(code,))
    if c.execute("select value from settings where key='live_queue'").fetchone()[0]=='true':
        c.execute("insert or ignore into queue_entries(token_id,status,created) values(?,'Waiting',?)",(code,now));c.execute("update service_tokens set status='In Queue' where id=?",(code,))
    else:c.execute("update service_tokens set status='Served' where id=?",(code,))
    if cur.rowcount!=1: c.rollback(); raise ValueError('Token has already been redeemed')
    c.commit(); return {'ok':True,'student_id':row['user_id'],'menu_id':row['menu_id'],'status':c.execute('select status from service_tokens where id=?',(code,)).fetchone()['status']}

def confirm_demo_payment(c, payment_id, user_id):
    c.execute('begin immediate')
    try:
        p=c.execute('select * from payments where id=? and user_id=?',(payment_id,user_id)).fetchone()
        if not p:raise ValueError('Payment not found')
        if p['status']!='Pending':raise ValueError('Only pending demo payments can be confirmed')
        cur=c.execute("update payments set status='Paid' where id=? and status='Pending'",(payment_id,))
        fee=c.execute("update fees set paid=paid+?, status=case when paid+?>=amount then 'Paid' else 'Partially Paid' end, ref=? where id=? and paid+?<=amount",
            (p['amount'],p['amount'],p['reference'],p['fee_id'],p['amount']))
        if cur.rowcount!=1 or fee.rowcount!=1:raise ValueError('The fee balance changed; refresh and retry')
        c.commit(); return c.execute('select * from payments where id=?',(payment_id,)).fetchone()
    except Exception:
        c.rollback(); raise
class Handler(BaseHTTPRequestHandler):
 def log_message(self,*a): pass
 def send(self,obj,status=200,ctype='application/json',extra_headers=None):
    b=obj if isinstance(obj,bytes) else json.dumps(obj,default=str).encode(); self.send_response(status); self.send_header('Content-Type',ctype); self.send_header('Content-Length',str(len(b))); origin=self.headers.get('Origin','') if hasattr(self,'headers') else ''
    if origin in ('http://127.0.0.1:8000','http://localhost:8000'):self.send_header('Access-Control-Allow-Origin',origin);self.send_header('Vary','Origin')
    self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer');self.send_header('Access-Control-Allow-Headers','Content-Type,Authorization');self.send_header('Access-Control-Allow-Methods','GET,POST,PUT,DELETE,OPTIONS')
    for k,v in (extra_headers or {}).items():self.send_header(k,v)
    self.end_headers(); self.wfile.write(b)
 def body(self):
    try:
     length=int(self.headers.get('Content-Length',0))
     if length<0 or length>3_000_000:return {}
     data=json.loads(self.rfile.read(length) or b'{}')
     return data if isinstance(data,dict) else {}
    except:return {}
 def user(self):
    auth=self.headers.get('Authorization',''); tok=auth[7:] if auth.startswith('Bearer ') else ''
    record=SESSIONS.get(tok)
    if not record:return None
    user,expires=record
    if datetime.datetime.now()>=expires: SESSIONS.pop(tok,None); return None
    return user
 def do_OPTIONS(self): self.send({})
 def do_GET(self):
    c=connect()
    try:return self.handle_get(c)
    finally:c.close()
 def handle_get(self,c):
    p=urlparse(self.path); path=p.path; u=self.user()
    if path=='/':
     with open(os.path.join(ROOT,'index.html'),'rb') as page:return self.send(page.read(),ctype='text/html; charset=utf-8')
    if path in ('/app.js','/menu-ui.js','/style.css'):
     mime='text/javascript; charset=utf-8' if path.endswith('.js') else 'text/css; charset=utf-8'
     with open(os.path.join(ROOT,path[1:]),'rb') as asset:return self.send(asset.read(),ctype=mime)
    if path=='/api/health': return self.send({'ok':True,'database':'SQLite','demo':True})
    if not u: return self.send({'error':'Please sign in'},401)
    uid=u['id']; today=datetime.date.today().isoformat()
    if path=='/api/me': return self.send(u)
    if path=='/api/profile':return self.send(dict(c.execute('select id,name,roll,department,academic_year,hostel,room,phone,email,mess_status,active,role from users where id=?',(uid,)).fetchone()))
    if path in ('/api/admin/students','/api/admin/students.csv') and u['role'] in ('admin','manager'):
     args=parse_qs(p.query);q=args.get('q',[''])[0].strip();department=args.get('department',[''])[0].strip();year=args.get('year',[''])[0].strip();hostel=args.get('hostel',[''])[0].strip();account=args.get('account_status',[''])[0].strip();mess=args.get('mess_status',[''])[0].strip();fee_status=args.get('fee_status',[''])[0].strip();month=datetime.date.today().strftime('%Y-%m')
     query="select u.id,u.name,u.email,u.roll,u.department,u.academic_year,u.hostel,u.room,u.phone,u.mess_status,u.active,coalesce((select f.status from fees f where f.user_id=u.id and f.month=?),'No record') fee_status,(select count(*) from attendance a where a.user_id=u.id) attendance_count from users u where u.role='student' and (u.name like ? or u.roll like ? or u.email like ?) and (?='' or u.department=?) and (?='' or u.academic_year=?) and (?='' or u.hostel=?) and (?='' or u.active=?) and (?='' or u.mess_status=?) and (?='' or coalesce((select f.status from fees f where f.user_id=u.id and f.month=?),'No record')=?) order by u.name limit 1000"
     rows=[dict(r) for r in c.execute(query,(month,f'%{q}%',f'%{q}%',f'%{q}%',department,department,year,year,hostel,hostel,account,1 if account=='Active' else 0,mess,mess,fee_status,month,fee_status))]
     if path.endswith('.csv'):
      stream=io.StringIO();writer=csv.DictWriter(stream,fieldnames=list(rows[0].keys()) if rows else ['id','name','email','roll','department','academic_year','hostel','room','phone','mess_status','active','fee_status','attendance_count']);writer.writeheader();writer.writerows(rows);return self.send(stream.getvalue().encode('utf-8'),ctype='text/csv; charset=utf-8',extra_headers={'Content-Disposition':'attachment; filename=smartmess-students.csv'})
     return self.send(rows)
    if path=='/api/admin/students':return self.send({'error':'Manager access is required'},403)
    if path=='/api/admin/booking-stats' and u['role'] in ('admin','manager'):
     eligible=c.execute("select count(*) from users where role='student' and active=1 and mess_status='Active'").fetchone()[0];active=c.execute("select count(*) from bookings where status='booked'").fetchone()[0];cancelled=c.execute("select count(*) from bookings where status='cancelled'").fetchone()[0]
     meals=[dict(r) for r in c.execute("select m.id,m.date,m.meal,count(distinct case when b.status='booked' then b.id end) expected,count(distinct a.id) actual,count(distinct case when b.status='cancelled' then b.id end) cancelled from menus m left join bookings b on b.menu_id=m.id left join attendance a on a.menu_id=m.id where m.date>=? group by m.id order by m.date,m.id",(today,))]
     return self.send({'eligible_students':eligible,'active_bookings':active,'cancelled_bookings':cancelled,'meals':meals})
    if path=='/api/admin/booking-stats':return self.send({'error':'Manager access is required'},403)
    if path=='/api/admin/complaints' and u['role'] in ('admin','manager'):
      filt=parse_qs(p.query);status=filt.get('status',[''])[0];category=filt.get('category',[''])[0];priority=filt.get('priority',[''])[0];assigned=filt.get('assigned_to',[''])[0]
      complaints=[]
      for row in c.execute("select r.id,r.status,r.created,case when d.anonymous=1 then 'Anonymous' else u.name end name,d.category,d.title,d.description,d.manager_response,d.photo,d.priority,d.assigned_to,a.name assignee_name from requests r join complaint_details d on d.request_id=r.id join users u on u.id=r.user_id left join users a on a.id=d.assigned_to where (?='' or r.status=?) and (?='' or d.category=?) and (?='' or d.priority=?) and (?='' or cast(d.assigned_to as text)=?) order by r.id desc",(status,status,category,category,priority,priority,assigned,assigned)):
       complaint=dict(row);photo=complaint.pop('photo',None)
       if photo:
        mime='image/png' if photo.startswith(b'\x89PNG') else 'image/jpeg' if photo.startswith(b'\xff\xd8\xff') else 'image/webp'
        complaint['photo_data']='data:'+mime+';base64,'+base64.b64encode(photo).decode('ascii')
       complaint['activity']=[dict(x) for x in c.execute('select a.activity_type,a.body,a.visibility,a.created,u.name actor_name from complaint_activity a left join users u on u.id=a.actor_id where a.request_id=? order by a.id desc',(complaint['id'],))]
       complaints.append(complaint)
      return self.send(complaints)
    if path=='/api/admin/complaints':return self.send({'error':'Manager access is required'},403)
    if path.startswith('/api/fees/receipt/'):
     try:payment_id=int(path.rsplit('/',1)[1])
     except ValueError:return self.send({'error':'Receipt id is invalid'},400)
     pmt=c.execute('select p.*,f.month,u.name,u.roll from payments p join fees f on f.id=p.fee_id join users u on u.id=p.user_id where p.id=?',(payment_id,)).fetchone()
     if not pmt or (u['role']=='student' and pmt['user_id']!=uid):return self.send({'error':'Receipt not found'},404)
     if pmt['status'] not in ('Paid','Partially Refunded','Refunded'):return self.send({'error':'Receipt is available only for successful payments'},400)
     pdf=receipt_pdf(['SMARTMESS DEMO PAYMENT RECEIPT',f"Student: {pmt['name']} ({pmt['roll']})",f"Billing month: {pmt['month']}",f"Reference: {pmt['reference']}",f"Amount: INR {pmt['amount']:.2f}",f"Method: {pmt['method']}",f"Status: {pmt['status']}",f"Date: {pmt['created']}",'DEMO RECEIPT - NOT A BANK OR TAX RECEIPT'])
     return self.send(pdf,ctype='application/pdf',extra_headers={'Content-Disposition':f'attachment; filename=SmartMess-{pmt["reference"]}.pdf'})
    if path=='/api/managed-menus':
     if u['role'] not in ('admin','manager','staff'):return self.send({'error':'Menu management is available to staff and managers'},403)
     return self.send([dict(r) for r in c.execute('''select m.*, (select count(*) from bookings b where b.menu_id=m.id and b.status='booked') booked
        from menus m order by case when m.date>=? then 0 else 1 end, m.date desc, m.id desc limit 200''',(today,))])
    if path=='/api/menus':
     result=[]
     for row in c.execute('select m.*, (select count(*) from bookings b where b.menu_id=m.id and b.status="booked") booked from menus m where date>=? and m.archived=0 order by date, case meal when "Breakfast" then 1 when "Lunch" then 2 when "Snacks" then 3 else 4 end limit 80',(today,)):
       entry=dict(row);entry['food_items']=[dict(x) for x in c.execute('select f.id,f.name,f.price,f.available,f.ingredients,f.dietary,f.jain,f.allergens,u.name vendor_name from food_items f left join users u on u.id=f.vendor_id where f.menu_id=? order by f.name',(entry['id'],))];result.append(entry)
     return self.send(result)
    if path=='/api/food/items':return self.send([dict(r) for r in c.execute('select f.*,u.name vendor_name from food_items f left join users u on u.id=f.vendor_id where f.available=1 or ? in (\'admin\',\'manager\',\'staff\') order by f.category,f.name',(u['role'],))])
    if path=='/api/orders':
     where='o.user_id=?' if u['role']=='student' else '1=1'
     if u['role'] not in ('student','staff','admin','manager'):return self.send({'error':'Order access denied'},403)
     orders=[]
     for order in c.execute(f'select o.*,u.name student_name from food_orders o join users u on u.id=o.user_id where {where} order by o.id desc limit 100',((uid,) if u['role']=='student' else ())):
      item=dict(order);item['items']=[dict(x) for x in c.execute('select i.name,oi.quantity,oi.unit_price from food_order_items oi join food_items i on i.id=oi.item_id where oi.order_id=?',(item['id'],))];item['token']=out(c.execute('select id,expires,status from service_tokens where order_id=?',(item['id'],)).fetchone());
      if item['token']:item['token']['qr_data_uri']=qr_data_uri(item['token']['id'])
      orders.append(item)
     return self.send(orders)
    if path=='/api/attendance/summary':
     start=datetime.date.today().replace(day=1).isoformat();counts={r['meal']:r['n'] for r in c.execute('select m.meal,count(*) n from attendance a join menus m on m.id=a.menu_id where a.user_id=? and m.date>=? group by m.meal',(uid,start))};total=c.execute('select count(*) from attendance a join menus m on m.id=a.menu_id where a.user_id=? and m.date>=?',(uid,start)).fetchone()[0];sessions=c.execute('select count(*) from menus where date>=? and date<=?',(start,today)).fetchone()[0]
     return self.send({'by_meal':counts,'total':total,'available_sessions':sessions,'percentage':round(100*total/sessions,1) if sessions else 0,'calendar':[dict(r) for r in c.execute('select date,meal,exists(select 1 from attendance a where a.menu_id=m.id and a.user_id=?) attended from menus m where date between ? and ? order by date,id',(uid,start,today))]})
    if path=='/api/admin/settings' and u['role'] in ('admin','manager'):return self.send({r['key']:r['value'] for r in c.execute('select * from settings')})
    if path=='/api/admin/settings':return self.send({'error':'Manager access is required'},403)
    if path=='/api/admin/assignees':
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     return self.send([dict(r) for r in c.execute("select id,name,role from users where active=1 and role in ('staff','manager','admin') order by role,name")])
    if path.startswith('/api/admin/students/') and path.endswith('/history'):
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     try:sid=int(path.split('/')[-2])
     except ValueError:return self.send({'error':'Student id is invalid'},400)
     student=c.execute("select id,name,roll,department,academic_year,hostel,room,phone,email,mess_status,active from users where id=? and role='student'",(sid,)).fetchone()
     if not student:return self.send({'error':'Student not found'},404)
     return self.send({'student':dict(student),'bookings':[dict(r) for r in c.execute('select b.status,m.date,m.meal from bookings b join menus m on m.id=b.menu_id where b.user_id=? order by m.date desc',(sid,))],'attendance':[dict(r) for r in c.execute('select m.date,m.meal,a.at,a.method from attendance a join menus m on m.id=a.menu_id where a.user_id=? order by m.date desc',(sid,))],'fees':[dict(r) for r in c.execute('select month,amount,paid,status from fees where user_id=? order by month desc',(sid,))],'payments':[dict(r) for r in c.execute('select amount,method,status,reference,created from payments where user_id=? order by created desc',(sid,))],'requests':[dict(r) for r in c.execute('select kind,message,status,created from requests where user_id=? order by created desc',(sid,))],'audit':[dict(r) for r in c.execute("select action,detail,created from audit_events where entity='student' and record_id=? order by id desc",(str(sid),))]})
    if path in ('/api/admin/fees','/api/admin/fees/report.csv'):
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     month=parse_qs(p.query).get('month',[''])[0];today_date=datetime.date.today();rows=[]
     for r in c.execute("select f.*,u.name,u.roll,u.department from fees f join users u on u.id=f.user_id where (?='' or f.month=?) order by f.month desc,u.name",(month,month)):
      row=dict(r);due=round(max(0,row['amount']-row['paid']),2);year,mon=map(int,row['month'].split('-'));lastday=calendar.monthrange(year,mon)[1];due_date=datetime.date(year,mon,lastday);row.update(due_amount=due,due_month=row['month'],overdue_days=max(0,(today_date-due_date).days),last_payment_date=c.execute("select max(created) from payments where fee_id=? and status in ('Paid','Partially Refunded','Refunded')",(row['id'],)).fetchone()[0]);rows.append(row)
     collection=c.execute("select coalesce(sum(p.amount),0)-coalesce((select sum(r.amount) from refunds r join payments p2 on p2.id=r.payment_id where p2.status in ('Paid','Partially Refunded','Refunded') and (?='' or substr(p2.created,1,7)=?)),0) from payments p where p.status in ('Paid','Partially Refunded','Refunded') and (?='' or substr(p.created,1,7)=?)",(month,month,month,month)).fetchone()[0]
     if path.endswith('.csv'):
      stream=io.StringIO();fields=['name','roll','department','month','amount','paid','due_amount','status','overdue_days','last_payment_date'];w=csv.DictWriter(stream,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(rows);return self.send(stream.getvalue().encode(),ctype='text/csv; charset=utf-8',extra_headers={'Content-Disposition':'attachment; filename=smartmess-fees.csv'})
     return self.send({'month':month or None,'collection':round(collection,2),'pending_total':round(sum(x['due_amount'] for x in rows),2),'defaulters':[x for x in rows if x['due_amount']>0],'fees':rows})
    if path in ('/api/admin/workers','/api/admin/workers/report.csv'):
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     month=parse_qs(p.query).get('month',[datetime.date.today().strftime('%Y-%m')])[0]
     workers=[]
     for r in c.execute('select * from workers order by name'):
      w=dict(r);paid=c.execute('select coalesce(sum(amount),0) from worker_salary_payments where worker_id=? and month=?',(w['id'],month)).fetchone()[0];w.update(month=month,payable=w['salary'] or 0,paid=paid,pending=max(0,(w['salary'] or 0)-paid));workers.append(w)
     if path.endswith('.csv'):
      stream=io.StringIO();fields=['worker_code','name','role','contact','joined','salary','status','month','payable','paid','pending'];writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(workers);return self.send(stream.getvalue().encode(),ctype='text/csv; charset=utf-8',extra_headers={'Content-Disposition':'attachment; filename=smartmess-staff-expenses.csv'})
     return self.send({'month':month,'workers':workers,'attendance':[dict(r) for r in c.execute('select a.*,w.name,w.worker_code from worker_attendance a join workers w on w.id=a.worker_id where substr(a.day,1,7)=? order by a.day desc',(month,))],'leaves':[dict(r) for r in c.execute('select l.*,w.name from worker_leaves l join workers w on w.id=l.worker_id order by l.id desc limit 100')],'payments':[dict(r) for r in c.execute('select p.*,w.name,w.worker_code from worker_salary_payments p join workers w on w.id=p.worker_id where p.month=? order by p.paid_at desc',(month,))]})
    if path=='/api/admin/worker-attendance':
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     return self.send([dict(r) for r in c.execute('select a.*,w.name,w.worker_code from worker_attendance a join workers w on w.id=a.worker_id order by a.day desc,w.name limit 500')])
    if path in ('/api/admin/inventory','/api/admin/inventory/transactions','/api/admin/inventory/alerts'):
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     if path.endswith('/transactions'):
      return self.send([dict(r) for r in c.execute('select t.*,i.item,s.name supplier_name,u.name actor_name from inventory_transactions t join inventory i on i.id=t.inventory_id left join suppliers s on s.id=t.supplier_id left join users u on u.id=t.actor_id order by t.id desc limit 500')])
     if path.endswith('/alerts'):
      expiry=(datetime.date.today()+datetime.timedelta(days=30)).isoformat();return self.send({'low_stock':[dict(r) for r in c.execute('select * from inventory where quantity<=coalesce(minimum_stock,threshold,0) order by item')],'expiring':[dict(r) for r in c.execute('select * from inventory where expiry_date is not null and expiry_date<=? order by expiry_date',(expiry,))]})
     return self.send([dict(r) for r in c.execute('select i.*,s.name supplier_name from inventory i left join suppliers s on s.id=i.supplier_id order by i.item')])
    if path=='/api/admin/suppliers':
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     suppliers=[]
     for row in c.execute('select s.*,group_concat(distinct si.item_name) supplied_items,(select count(*) from purchase_orders po where po.supplier_id=s.id) purchase_count from suppliers s left join supplier_items si on si.supplier_id=s.id group by s.id order by s.name'):
      supplier=dict(row);supplier['purchase_history']=[dict(po) for po in c.execute('select id,order_date,expected_delivery,status,payment_status,total from purchase_orders where supplier_id=? order by id desc',(supplier['id'],))];suppliers.append(supplier)
     return self.send(suppliers)
    if path=='/api/admin/purchases':
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     result=[]
     for r in c.execute('select po.*,s.name supplier_name from purchase_orders po join suppliers s on s.id=po.supplier_id order by po.id desc'):
      po=dict(r);po['items']=[dict(x) for x in c.execute('select * from purchase_order_items where order_id=?',(po['id'],))];result.append(po)
     return self.send(result)
    if path=='/api/admin/analytics' or path=='/api/admin/analytics.csv':
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     args=parse_qs(p.query);start=args.get('start',[''])[0];end=args.get('end',[''])[0];category=args.get('category',[''])[0];today_date=datetime.date.today();start=start or today_date.replace(day=1).isoformat();end=end or today_date.isoformat()
     try:datetime.date.fromisoformat(start);datetime.date.fromisoformat(end)
     except ValueError:return self.send({'error':'Use ISO dates for the analytics range'},400)
     cards={'students':c.execute("select count(*) from users where role='student'").fetchone()[0],'active_subscriptions':c.execute("select count(*) from users where role='student' and active=1 and mess_status='Active'").fetchone()[0],'attendance':c.execute('select count(*) from attendance a join menus m on m.id=a.menu_id where m.date between ? and ?',(start,end)).fetchone()[0],'bookings':c.execute("select count(*) from bookings b join menus m on m.id=b.menu_id where m.date between ? and ? and b.status='booked'",(start,end)).fetchone()[0],'fees_collected':c.execute("select coalesce(sum(p.amount),0)-coalesce((select sum(r.amount) from refunds r join payments p2 on p2.id=r.payment_id where substr(p2.created,1,10) between ? and ?),0) from payments p where p.status in ('Paid','Partially Refunded','Refunded') and substr(p.created,1,10) between ? and ?",(start,end,start,end)).fetchone()[0],'pending_fees':c.execute('select coalesce(sum(amount-paid),0) from fees').fetchone()[0],'workers':c.execute("select count(*) from workers where status='Active'").fetchone()[0],'inventory_alerts':c.execute('select count(*) from inventory where quantity<=coalesce(minimum_stock,threshold,0) or (expiry_date is not null and expiry_date<=?)',(end,)).fetchone()[0],'pending_complaints':c.execute("select count(*) from requests where kind='Complaint' and status='Pending'").fetchone()[0],'expenses':c.execute("select coalesce(sum(amount),0) from expenses where substr(created,1,10) between ? and ? and (? is null or category=?)",(start,end,category or None,category)).fetchone()[0]}
     if path.endswith('.csv'):
      stream=io.StringIO();writer=csv.writer(stream);writer.writerow(['metric','value']);writer.writerows(cards.items());return self.send(stream.getvalue().encode(),ctype='text/csv; charset=utf-8',extra_headers={'Content-Disposition':'attachment; filename=smartmess-analytics.csv'})
     cards['fees_collected']=round(cards['fees_collected'],2);cards['expenses']=round(cards['expenses'],2);cards.update(start=start,end=end,category=category,attendance_by_meal=[dict(r) for r in c.execute('select m.meal,count(*) count from attendance a join menus m on m.id=a.menu_id where m.date between ? and ? group by m.meal',(start,end))],expenses_by_category=[dict(r) for r in c.execute("select category,sum(amount) total from expenses where substr(created,1,10) between ? and ? and (? is null or category=?) group by category order by total desc",(start,end,category or None,category))],fees_by_month=[dict(r) for r in c.execute("select substr(created,1,7) month,sum(amount) total from payments where status in ('Paid','Partially Refunded','Refunded') and substr(created,1,10) between ? and ? group by substr(created,1,7) order by month",(start,end))]);return self.send(cards)
    if path in ('/api/admin/preparations','/api/admin/preparations/history','/api/admin/waste'):
     if u['role'] not in ('admin','manager','staff'):return self.send({'error':'Staff access is required'},403)
     args=parse_qs(p.query)
     try:start,end=safe_range(args)
     except ValueError as e:return self.send({'error':str(e)},400)
     if path.endswith('/history'):
      return self.send([dict(r) for r in c.execute('select h.*,p.food_item,p.unit,m.date,m.meal,u.name actor_name from meal_preparation_history h join meal_preparations p on p.id=h.preparation_id join menus m on m.id=p.menu_id left join users u on u.id=h.actor_id where m.date between ? and ? order by h.id desc limit 1000',(start,end))])
     rows=[dict(r) for r in c.execute('select p.*,m.date,m.meal,u.name actor_name from meal_preparations p join menus m on m.id=p.menu_id left join users u on u.id=p.actor_id where m.date between ? and ? order by m.date desc,m.meal,p.food_item',(start,end))]
     if path.endswith('/waste'):
      def waste_rollup(sql,params):
       result=[]
       for r in c.execute(sql,params):
        x=dict(r);x['waste_percentage']=round(100*x['wasted']/x['prepared'],2) if x['prepared'] else 0;result.append(x)
       return result
      daily=waste_rollup("select m.date period,sum(p.prepared_quantity) prepared,sum(case when p.id=(select min(p2.id) from meal_preparations p2 where p2.menu_id=p.menu_id) then p.actual_students else 0 end) served,sum(p.remaining_quantity) remaining,sum(p.wasted_quantity) wasted,sum(p.waste_cost) loss from meal_preparations p join menus m on m.id=p.menu_id where m.date between ? and ? group by m.date order by m.date",(start,end))
      weekly=waste_rollup("select strftime('%Y-W%W',m.date) period,sum(p.prepared_quantity) prepared,sum(case when p.id=(select min(p2.id) from meal_preparations p2 where p2.menu_id=p.menu_id) then p.actual_students else 0 end) served,sum(p.remaining_quantity) remaining,sum(p.wasted_quantity) wasted,sum(p.waste_cost) loss from meal_preparations p join menus m on m.id=p.menu_id where m.date between ? and ? group by period order by period",(start,end))
      monthly=waste_rollup("select substr(m.date,1,7) period,sum(p.prepared_quantity) prepared,sum(case when p.id=(select min(p2.id) from meal_preparations p2 where p2.menu_id=p.menu_id) then p.actual_students else 0 end) served,sum(p.remaining_quantity) remaining,sum(p.wasted_quantity) wasted,sum(p.waste_cost) loss from meal_preparations p join menus m on m.id=p.menu_id where m.date between ? and ? group by period order by period",(start,end))
      by_item=waste_rollup("select m.meal,p.food_item item,sum(p.prepared_quantity) prepared,sum(case when p.id=(select min(p2.id) from meal_preparations p2 where p2.menu_id=p.menu_id) then p.actual_students else 0 end) served,sum(p.remaining_quantity) remaining,sum(p.wasted_quantity) wasted,sum(p.waste_cost) loss from meal_preparations p join menus m on m.id=p.menu_id where m.date between ? and ? group by m.meal,p.food_item order by loss desc",(start,end))
      return self.send({'start':start,'end':end,'daily':daily,'weekly':weekly,'monthly':monthly,'by_item':by_item,'total_prepared':round(sum(x['prepared_quantity'] for x in rows),2),'total_wasted':round(sum(x['wasted_quantity'] for x in rows),2),'total_waste_cost':round(sum(x['waste_cost'] for x in rows),2),'waste_percentage':round(100*sum(x['wasted_quantity'] for x in rows)/sum(x['prepared_quantity'] for x in rows),2) if sum(x['prepared_quantity'] for x in rows) else 0,'preparations':rows})
     return self.send(rows)
    if path=='/api/admin/demand':
     if u['role'] not in ('admin','manager','staff'):return self.send({'error':'Staff access is required'},403)
     args=parse_qs(p.query);target=args.get('date',[datetime.date.today().isoformat()])[0]
     try:target_day=datetime.date.fromisoformat(target);per_person=float(args.get('serving_per_student',['1'])[0])
     except (ValueError,TypeError):return self.send({'error':'Enter a valid date and serving estimate'},400)
     if not math.isfinite(per_person) or per_person<=0 or per_person>100:return self.send({'error':'Serving estimate must be between 0 and 100'},400)
     results=[]
     for menu in c.execute('select * from menus where date=? order by id',(target,)):
      current=c.execute("select count(*) from bookings where menu_id=? and status='booked'",(menu['id'],)).fetchone()[0];actual=c.execute('select count(*) from attendance where menu_id=?',(menu['id'],)).fetchone()[0]
      historical=[]
      for hist in c.execute("select m.date,count(distinct a.id) actual,count(distinct case when b.status='booked' then b.id end) booked from menus m left join attendance a on a.menu_id=m.id left join bookings b on b.menu_id=m.id where m.meal=? and m.date<? and m.date>=? group by m.id having count(distinct a.id)>0 order by m.date desc",(menu['meal'],target,(target_day-datetime.timedelta(days=120)).isoformat())):
       if datetime.date.fromisoformat(hist['date']).weekday()==target_day.weekday():historical.append((hist['actual'],hist['booked']))
      historical=historical[:30];n=len(historical);avg=statistics.mean([x[0] for x in historical]) if n else None;conversion=statistics.mean([min(1.5,x[0]/x[1]) for x in historical if x[1]>0]) if any(x[1]>0 for x in historical) else None
      leave_counts=[]
      for lv in c.execute("select distinct r.user_id,ld.last_minute,ld.meals from requests r join leave_details ld on ld.request_id=r.id where r.kind='Leave' and ld.start_date<=? and ld.end_date>=? and (r.status='Approved' or ld.last_minute=1)",(target,target)):
       try:meals=json.loads(lv['meals'])
       except (TypeError,json.JSONDecodeError):meals=[]
       if menu['meal'] in meals:leave_counts.append((lv['user_id'],lv['last_minute']))
      leave_users={x[0] for x in leave_counts};approved_leave=sum(1 for _,last in leave_counts if not last);last_minute=sum(1 for _,last in leave_counts if last)
      adjusted_bookings=max(0,current-len(leave_users));booking_estimate=adjusted_bookings*conversion if conversion is not None else float(adjusted_bookings)
      baseline=avg if avg is not None else booking_estimate
      predicted=float(max(0,round(.7*baseline+.3*booking_estimate)))
      sigma=statistics.stdev([x[0] for x in historical]) if n>=5 else None;low=max(0,round(predicted-sigma)) if sigma is not None else None;high=round(predicted+sigma) if sigma is not None else None
      observed=target_day<=datetime.date.today()
      results.append({'menu_id':menu['id'],'date':target,'weekday':target_day.strftime('%A'),'meal':menu['meal'],'food_items':menu['items'],'predicted_demand':round(predicted),'prediction_low':low,'prediction_high':high,'historical_average':round(avg,2) if avg is not None else None,'historical_samples':n,'booked_count':current,'approved_leave_count':approved_leave,'last_minute_absences':last_minute,'actual_attendance':actual if observed else None,'prediction_error':round(actual-predicted,2) if observed else None,'recommended_preparation':math.ceil(predicted*per_person),'serving_per_student':per_person,'assumptions':['70% same-weekday historical attendance average and 30% booking-based estimate' if avg is not None else 'No matching weekday attendance history; prediction falls back to current bookings after leave adjustments','Booking conversion learned from same-meal historical attendance/bookings' if conversion is not None else 'No booking conversion sample; current adjusted booking count is used directly','Approved and last-minute leave counts are removed from current booking estimate','Prediction range shown only with at least 5 same-weekday observations']})
     return self.send({'date':target,'serving_per_student':per_person,'meals':results})
    if path=='/api/admin/financials':
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     try:start,end=safe_range(parse_qs(p.query))
     except ValueError as e:return self.send({'error':str(e)},400)
     return self.send(financial_summary(c,start,end))
    if path=='/api/admin/expenses' or path=='/api/admin/expenses.csv':
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     args=parse_qs(p.query)
     try:start,end=safe_range(args);limit=min(500,max(1,int(args.get('limit',['100'])[0])));offset=max(0,int(args.get('offset',['0'])[0]));category=args.get('category',[''])[0].strip();status=args.get('status',[''])[0].strip()
     except (ValueError,TypeError) as e:return self.send({'error':str(e) or 'Invalid expense filter'},400)
     if status and status not in ('Pending','Approved','Rejected'):return self.send({'error':'Expense status filter is invalid'},400)
     rows=[dict(r) for r in c.execute("select id,category,amount,note,created,status,approved_by,reviewed_at,updated,receipt_type from expenses where substr(created,1,10) between ? and ? and (? is null or category=?) and (? is null or status=?) order by created desc limit ? offset ?",(start,end,category or None,category,status or None,status,limit,offset))]
     if path.endswith('.csv'):
      stream=io.StringIO();fields=['id','category','amount','note','created','status','approved_by','reviewed_at'];writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(rows);return self.send(stream.getvalue().encode(),ctype='text/csv; charset=utf-8',extra_headers={'Content-Disposition':'attachment; filename=smartmess-expenses.csv'})
     anomalies=[]
     for row in rows:anomalies.append(expense_anomaly(c,row))
     c.commit();return self.send({'start':start,'end':end,'category':category or None,'status':status or None,'expenses':rows,'anomalies':anomalies,'total':c.execute("select count(*) from expenses where substr(created,1,10) between ? and ? and (? is null or category=?) and (? is null or status=?)",(start,end,category or None,category,status or None,status)).fetchone()[0],'limit':limit,'offset':offset})
    if path.startswith('/api/admin/expenses/') and path.endswith('/receipt'):
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     try:eid=int(path.split('/')[-2])
     except ValueError:return self.send({'error':'Expense id is invalid'},400)
     row=c.execute('select receipt,receipt_type from expenses where id=?',(eid,)).fetchone()
     if not row or not row['receipt']:return self.send({'error':'Receipt not found'},404)
     return self.send(row['receipt'],ctype=row['receipt_type'] or 'application/octet-stream',extra_headers={'Content-Disposition':f'inline; filename=expense-{eid}'})
    if path.startswith('/api/admin/reports/'):
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     name=path.rsplit('/',1)[1];kind,sep,fmt=name.rpartition('.')
     if not sep or fmt not in ('csv','pdf'):return self.send({'error':'Use a supported report .csv or .pdf'},400)
     args=parse_qs(p.query)
     try:start,end=safe_range(args)
     except ValueError as e:return self.send({'error':str(e)},400)
     queries={
      'attendance':('select u.name,u.roll,m.date,m.meal,a.at,a.method from attendance a join users u on u.id=a.user_id join menus m on m.id=a.menu_id where m.date between ? and ? order by m.date,m.meal,u.name',(start,end)),
      'bookings':('select u.name,u.roll,m.date,m.meal,b.status,b.created from bookings b join users u on u.id=b.user_id join menus m on m.id=b.menu_id where m.date between ? and ? order by m.date,m.meal,u.name',(start,end)),
      'tokens':('select substr(st.id,-4) token_suffix, u.name,u.roll,m.date,m.meal,st.status,st.created issued,st.expires,st.redeemed_by from service_tokens st join users u on u.id=st.user_id left join menus m on m.id=st.menu_id where substr(st.created,1,10) between ? and ? order by st.created',(start,end)),
      'worker-attendance':('select w.worker_code,w.name,w.role,a.day,a.status,a.note from worker_attendance a join workers w on w.id=a.worker_id where a.day between ? and ? order by a.day,w.name',(start,end)),
      'salaries':('select w.worker_code,w.name,p.month,p.amount,p.method,p.reference,p.paid_at from worker_salary_payments p join workers w on w.id=p.worker_id where substr(p.paid_at,1,10) between ? and ? order by p.paid_at',(start,end)),
      'fees':("select u.name,u.roll,f.month due_month,f.amount,f.paid,max(0,f.amount-f.paid) due_amount,f.status,round(max(0,julianday('now')-julianday(date(f.month||'-01','start of month','+1 month','-1 day')))) overdue_days,(select max(created) from payments p where p.fee_id=f.id and p.status in ('Paid','Partially Refunded','Refunded')) last_payment_date from fees f join users u on u.id=f.user_id where f.month between substr(?,1,7) and substr(?,1,7) order by f.month desc,u.name",(start,end)),
      'inventory':('select item,category,quantity,unit,minimum_stock,purchase_price,supplier_name,expiry_date,storage_location from (select i.*,s.name supplier_name from inventory i left join suppliers s on s.id=i.supplier_id) order by item',()),
      'suppliers':('select id,name,contact,email,phone,address,status,created from suppliers order by name',()),
      'purchases':('select po.id,s.name supplier,po.order_date,po.expected_delivery,po.status,po.payment_status,po.total,i.item_name,i.ordered_qty,i.received_qty,i.unit_price from purchase_orders po join suppliers s on s.id=po.supplier_id join purchase_order_items i on i.order_id=po.id where po.order_date between ? and ? order by po.id,i.id',(start,end)),
      'food-waste':('select m.date,m.meal,p.food_item,p.prepared_quantity,p.expected_students,p.actual_students,p.remaining_quantity,p.wasted_quantity,p.unit,p.unit_cost,p.waste_cost,case when p.prepared_quantity>0 then round(100.0*p.wasted_quantity/p.prepared_quantity,2) else 0 end waste_percentage from meal_preparations p join menus m on m.id=p.menu_id where m.date between ? and ? order by m.date,m.meal,p.food_item',(start,end)),
      'expenses':("select id,category,amount,note,created,status,reviewed_at from expenses where substr(created,1,10) between ? and ? order by created",(start,end)),
      'complaints':("select r.id,case when d.anonymous=1 then 'Anonymous' else u.name end student,d.category,d.title,d.description,r.status,r.created,d.manager_response,d.priority from requests r join complaint_details d on d.request_id=r.id join users u on u.id=r.user_id where r.kind='Complaint' and substr(r.created,1,10) between ? and ? order by r.created",(start,end)),
     }
     if kind=='financial':rows=[financial_summary(c,start,end)]
     elif kind=='expense-anomalies':
      rows=[expense_anomaly(c,r) for r in c.execute('select * from expenses where substr(created,1,10) between ? and ? order by created desc',(start,end)).fetchall()];c.commit()
     elif kind in queries:rows=[dict(r) for r in c.execute(*queries[kind])]
     else:return self.send({'error':'Unknown report type'},404)
     if fmt=='csv':
      stream=io.StringIO();generated=datetime.datetime.now().isoformat(timespec='seconds');fields=list(rows[0].keys()) if rows else ['message'];fields+=['report_generated','report_row_count','report_summary'];writer=csv.DictWriter(stream,fieldnames=fields,extrasaction='ignore');writer.writeheader()
      for row in rows:writer.writerow({**row,'report_generated':generated,'report_row_count':len(rows)})
      numeric_keys=[key for key in (rows[0].keys() if rows else []) if any(word in key.lower() for word in ('amount','total','quantity','wasted','prepared','received','revenue','expense','refund','balance','attendance','booked','demand','loss')) and key.lower() not in ('id','report_row_count')]
      footer={'report_generated':generated,'report_row_count':len(rows),'report_summary':'TOTAL'}
      for key in numeric_keys:
       try:footer[key]=round(sum(float(row[key] or 0) for row in rows),2)
       except (TypeError,ValueError,KeyError):pass
      writer.writerow(footer if rows else {'message':'No records match the filter','report_generated':generated,'report_row_count':0,'report_summary':'EMPTY'})
      return self.send(stream.getvalue().encode(),ctype='text/csv; charset=utf-8',extra_headers={'Content-Disposition':f'attachment; filename=smartmess-{kind}.csv'})
     pdf=report_pdf('SMARTMESS '+kind.upper()+' REPORT',[{k:v for k,v in row.items() if k not in ('receipt','photo')} for row in rows],datetime.datetime.now().isoformat(timespec='minutes'));return self.send(pdf,ctype='application/pdf',extra_headers={'Content-Disposition':f'attachment; filename=smartmess-{kind}.pdf'})
    if path=='/api/notices':
     return self.send([dict(r) for r in c.execute("select * from notices where status='Published' and (expires is null or expires>=?) and (audience='All' or audience=?) order by id desc",(datetime.date.today().isoformat(),u['role']))])
    if path=='/api/admin/notices' and u['role'] in ('admin','manager'):
     return self.send([dict(r) for r in c.execute('select * from notices order by id desc')])
    if path=='/api/admin/notices':return self.send({'error':'Manager access is required'},403)
    if path=='/api/queue':
     enabled=c.execute("select value from settings where key='live_queue'").fetchone()[0]=='true'
     if not enabled:return self.send({'error':'Live queue is disabled'},403)
     return self.send([dict(r) for r in c.execute("select q.id,q.status,q.created,(select count(*)+1 from queue_entries p where p.status='Waiting' and p.id<q.id) position,st.id token_id from queue_entries q join service_tokens st on st.id=q.token_id where st.user_id=? and q.status='Waiting' order by q.id",(uid,))])
    if path=='/api/dashboard':
     totals=c.execute('select count(*) meals from attendance where user_id=?',(uid,)).fetchone()['meals']; fees=c.execute('select * from fees where user_id=? order by month desc limit 1',(uid,)).fetchone(); bookings=c.execute('select count(*) n from bookings where user_id=? and status="booked"',(uid,)).fetchone()['n']
     notices=[dict(r) for r in c.execute("select * from notices where status='Published' and (expires is null or expires>=?) and (audience='All' or audience=?) order by id desc limit 5",(today,u['role']))]
     return self.send({'meals':totals,'bookings':bookings,'fee':out(fees),'notices':notices,'attendance':[dict(r) for r in c.execute('select a.*,m.date,m.meal from attendance a join menus m on m.id=a.menu_id where user_id=? order by a.id desc limit 20',(uid,))]})
    if path=='/api/attendance':
     return self.send([dict(r) for r in c.execute('select a.id,a.at,a.method,a.reason,m.date,m.meal from attendance a join menus m on m.id=a.menu_id where a.user_id=? order by m.date desc,a.at desc',(uid,))])
    if path=='/api/attendance/options':
     since=(datetime.date.today()-datetime.timedelta(days=30)).isoformat()
     return self.send([dict(r) for r in c.execute('select id,date,meal,items from menus where date between ? and ? order by date desc,id',(since,today))])
    if path=='/api/fees':
     return self.send({'fees':[dict(r) for r in c.execute('select * from fees where user_id=? order by month desc',(uid,))], 'payments':[dict(r) for r in c.execute('select * from payments where user_id=? order by id desc',(uid,))], 'refunds':[dict(r) for r in c.execute('select r.* from refunds r join payments p on p.id=r.payment_id where p.user_id=? order by r.id desc',(uid,))], 'demo_mode':True})
    if path=='/api/service/today' and u['role'] in ('staff','manager','admin'):
     return self.send({'menus':[dict(r) for r in c.execute('select * from menus where date=? order by id',(today,))], 'bookings':[dict(r) for r in c.execute("select b.id,b.status,u.name,u.roll,m.meal,m.date from bookings b join users u on u.id=b.user_id join menus m on m.id=b.menu_id where m.date>=? and b.status='booked' order by m.date,m.id",(today,))], 'pending_tokens':[dict(r) for r in c.execute("select st.id,st.expires,st.status,u.name,u.roll,m.meal from service_tokens st join users u on u.id=st.user_id left join menus m on m.id=st.menu_id where st.status in ('Active','In Queue') and st.expires>=? order by st.created",(datetime.datetime.now().isoformat(),))], 'orders':[dict(r) for r in c.execute("select o.*,u.name student_name from food_orders o join users u on u.id=o.user_id where o.status in ('Confirmed','Preparing','Ready') order by o.id")], 'queue':[dict(r) for r in c.execute("select q.*,st.id token_id,u.name student_name from queue_entries q join service_tokens st on st.id=q.token_id join users u on u.id=st.user_id where q.status='Waiting' order by q.id")], 'recent':[dict(r) for r in c.execute('select a.*,s.name student_name,s.roll,m.meal,m.date from attendance a join users s on s.id=a.user_id join menus m on m.id=a.menu_id where m.date=? order by a.at desc limit 40',(today,))]})
    if path=='/api/service/today':return self.send({'error':'Staff access is required'},403)
    if path=='/api/bookings': return self.send([dict(r) for r in c.execute('select b.*,m.date,m.meal,m.items from bookings b join menus m on m.id=b.menu_id where b.user_id=? order by m.date desc',(uid,))])
    if path=='/api/requests':
     rows=[]
     for row in c.execute('select r.*,d.category,d.title,d.manager_response,d.resolved_at,ld.start_date leave_start,ld.end_date leave_end,ld.meals affected_meals,ld.last_minute from requests r left join complaint_details d on d.request_id=r.id left join leave_details ld on ld.request_id=r.id where r.user_id=? order by r.id desc',(uid,)):
      item=dict(row)
      if item['kind']=='Complaint':
       item['history']=[dict(h) for h in c.execute('select status,manager_response,changed_at from complaint_history where request_id=? order by id',(item['id'],))]
       item['activity']=[dict(a) for a in c.execute("select activity_type,body,created from complaint_activity where request_id=? and visibility='student' order by id",(item['id'],))]
      rows.append(item)
     return self.send(rows)
    if path=='/api/admin/summary' and u['role'] in ('admin','manager'):
     return self.send({'students':c.execute("select count(*) from users where role='student'").fetchone()[0],'bookings':c.execute("select count(*) from bookings where status='booked'").fetchone()[0],'requests':[dict(r) for r in c.execute("select r.*,case when r.kind='Complaint' and coalesce(d.anonymous,0)=1 then 'Anonymous' else u.name end name,ld.start_date leave_start,ld.end_date leave_end,ld.meals affected_meals,ld.last_minute from requests r join users u on u.id=r.user_id left join complaint_details d on d.request_id=r.id left join leave_details ld on ld.request_id=r.id order by r.id desc")],'inventory':[dict(r) for r in c.execute('select * from inventory')],'expenses':[dict(r) for r in c.execute('select id,category,amount,note,created,status,reviewed_at from expenses order by id desc limit 12')],'workers':[dict(r) for r in c.execute('select * from workers')],'fees':[dict(r) for r in c.execute('select f.*,u.name,u.roll from fees f join users u on u.id=f.user_id order by f.month desc,u.name limit 100')],'payments':[dict(r) for r in c.execute('select p.*,u.name,u.roll,f.month from payments p join users u on u.id=p.user_id join fees f on f.id=p.fee_id order by p.id desc limit 100')],'today_attendance':[dict(r) for r in c.execute('select a.*,u.name,u.roll,m.meal from attendance a join users u on u.id=a.user_id join menus m on m.id=a.menu_id where m.date=? order by a.at desc',(today,))]})
    if path=='/api/admin/summary':return self.send({'error':'Manager access is required'},403)
    return self.send({'error':'Not found'},404)
 def do_POST(self):
    c=connect()
    try:return self.handle_post(c)
    finally:c.close()
 def handle_post(self,c):
    p=urlparse(self.path).path; d=self.body()
    if p=='/api/login':
     email=d.get('email',''); password=d.get('password','')
     if not isinstance(email,str) or not isinstance(password,str) or len(password)>1024:return self.send({'error':'Email or password is invalid'},400)
     ip=getattr(self,'client_address',('local',))[0];stamp=datetime.datetime.now();failure=LOGIN_FAILURES.get(ip)
     if failure and failure[0]>stamp-datetime.timedelta(minutes=10) and failure[1]>=8:return self.send({'error':'Too many sign-in attempts. Try again in 10 minutes.'},429)
     r=c.execute('select * from users where lower(email)=lower(?) and active=1',(email.strip(),)).fetchone()
     if not r or not verify_password(password,r['password']):
      begin,count=failure if failure and failure[0]>stamp-datetime.timedelta(minutes=10) else (stamp,0);LOGIN_FAILURES[ip]=(begin,count+1);return self.send({'error':'Email or password is incorrect'},401)
     LOGIN_FAILURES.pop(ip,None)
     if not r['password'].startswith('pbkdf2_sha256$'):c.execute('update users set password=? where id=?',(hashed(password),r['id']));c.commit()
     token=secrets.token_urlsafe(32); u=dict(r); u.pop('password'); SESSIONS[token]=(u,datetime.datetime.now()+SESSION_TTL); return self.send({'token':token,'user':u})
    u=self.user()
    if not u:return self.send({'error':'Please sign in'},401)
    uid=u['id']; now=datetime.datetime.now().isoformat(); today=datetime.date.today().isoformat()
    if p in ('/api/managed-menus','/api/managed-menus/copy'):
     if u['role'] not in ('admin','manager','staff'):return self.send({'error':'Menu management is available to staff and managers'},403)
     try:
      with c:
       if p.endswith('/copy'):result={'count':menu_schedule.copy_day(c,d.get('source'),d.get('date'))}
       else:result={'id':menu_schedule.create(c,d)}
      return self.send({'ok':True,**result})
     except ValueError as e:return self.send({'error':str(e)},400)
     except sqlite3.IntegrityError:return self.send({'error':'A menu already exists for this date and meal'},409)
    if p=='/api/admin/preparations':
     if u['role'] not in ('staff','manager','admin'):return self.send({'error':'Staff access is required'},403)
     try:
      menu_id=int(d.get('menu_id'));food=str(d.get('food_item','')).strip();prepared=float(d.get('prepared_quantity'));remaining=float(d.get('remaining_quantity'));wasted=float(d.get('wasted_quantity'));unit=str(d.get('unit','servings')).strip();unit_cost=float(d.get('unit_cost',0));expected=int(d.get('expected_students',c.execute("select count(*) from bookings where menu_id=? and status='booked'",(menu_id,)).fetchone()[0]));actual=int(d.get('actual_students',c.execute('select count(*) from attendance where menu_id=?',(menu_id,)).fetchone()[0]))
      if not all(math.isfinite(x) for x in (prepared,remaining,wasted,unit_cost)) or min(prepared,remaining,wasted,unit_cost,expected,actual)<0 or remaining+wasted>prepared or not food or len(food)>200 or not unit or len(unit)>30:raise ValueError()
      if not c.execute('select 1 from menus where id=?',(menu_id,)).fetchone():raise ValueError()
     except (ValueError,TypeError,OverflowError):return self.send({'error':'Preparation quantities, meal and unit must be valid; remaining plus waste cannot exceed prepared quantity'},400)
     waste_cost=round(wasted*unit_cost,2)
     try:
      c.execute('begin immediate');c.execute('''insert into meal_preparations(menu_id,food_item,prepared_quantity,expected_students,actual_students,remaining_quantity,wasted_quantity,unit,unit_cost,waste_cost,actor_id,updated) values(?,?,?,?,?,?,?,?,?,?,?,?)
       on conflict(menu_id,food_item) do update set prepared_quantity=excluded.prepared_quantity,expected_students=excluded.expected_students,actual_students=excluded.actual_students,remaining_quantity=excluded.remaining_quantity,wasted_quantity=excluded.wasted_quantity,unit=excluded.unit,unit_cost=excluded.unit_cost,waste_cost=excluded.waste_cost,actor_id=excluded.actor_id,updated=excluded.updated''',(menu_id,food,prepared,expected,actual,remaining,wasted,unit,unit_cost,waste_cost,uid,now))
      row=c.execute('select id from meal_preparations where menu_id=? and food_item=?',(menu_id,food)).fetchone();pid=row['id'];c.execute('insert into meal_preparation_history(preparation_id,prepared_quantity,expected_students,actual_students,remaining_quantity,wasted_quantity,unit_cost,waste_cost,actor_id,created) values(?,?,?,?,?,?,?,?,?,?)',(pid,prepared,expected,actual,remaining,wasted,unit_cost,waste_cost,uid,now));audit(c,uid,'meal_preparation',pid,'Recorded',f'{food}; waste={wasted} {unit}');c.commit();return self.send({'ok':True,'id':pid,'waste_cost':waste_cost})
     except sqlite3.IntegrityError as e:c.rollback();return self.send({'error':'Preparation could not be saved: '+str(e)},400)
    if p=='/api/admin/expenses':
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     categories=('Groceries','Vegetables','Dairy','Gas','Electricity','Salaries','Repairs','Maintenance','Miscellaneous')
     category=d.get('category');note=d.get('note','')
     try:amount=round(float(d.get('amount')),2);receipt,receipt_type=decode_receipt(d.get('receipt_data'))
     except (TypeError,ValueError,base64.binascii.Error) as e:return self.send({'error':str(e) or 'Enter a valid amount and receipt'},400)
     if category not in categories or not math.isfinite(amount) or amount<=0 or not isinstance(note,str) or len(note)>1000:return self.send({'error':'Select an expense category and enter a positive amount'},400)
     cur=c.execute("insert into expenses(category,amount,note,created,status,receipt,receipt_type,updated) values(?,?,?,?,'Pending',?,?,?)",(category,amount,note.strip(),now,receipt,receipt_type,now));audit(c,uid,'expense',cur.lastrowid,'Created','Pending approval');c.commit();return self.send({'ok':True,'id':cur.lastrowid,'status':'Pending'})
    if p=='/api/admin/students/import':
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     raw=d.get('csv','')
     if not isinstance(raw,str) or len(raw)>2_000_000:return self.send({'error':'CSV must be text under 2 MB'},400)
     try:
      rows=list(csv.DictReader(io.StringIO(raw)))
      if not rows or len(rows)>1000:raise ValueError('CSV needs 1 to 1000 student rows')
      c.execute('begin immediate');created=[]
      for row in rows:
       name=str(row.get('name') or '').strip();roll=str(row.get('roll') or '').strip();email=str(row.get('email') or '').strip();password=str(row.get('password') or 'mess1234').strip() or 'mess1234'
       if not all((name,roll,email)) or '@' not in email or len(password)<8 or len(password)>1024:raise ValueError('Each row needs name, roll, email and a password of 8 to 1024 characters')
       cur=c.execute("insert into users(name,email,password,role,roll,department,academic_year,hostel,room,phone,mess_status,active) values(?,?,?,'student',?,?,?,?,?,?,?,1)",(name,email,hashed(password),roll,str(row.get('department') or '').strip(),str(row.get('academic_year') or '').strip(),str(row.get('hostel') or '').strip(),str(row.get('room') or '').strip(),str(row.get('phone') or '').strip(),str(row.get('mess_status') or 'Active').strip()))
       audit(c,uid,'student',cur.lastrowid,'Imported',roll);created.append(cur.lastrowid)
      c.commit();return self.send({'ok':True,'created':len(created),'ids':created})
     except (ValueError,AttributeError,csv.Error,sqlite3.IntegrityError) as e:c.rollback();return self.send({'error':str(e) or 'CSV contains duplicate students'},400)
    if p=='/api/admin/offline-payment':
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     try:fee_id=int(d.get('fee_id'));amount=round(float(d.get('amount')),2);method=d.get('method','Cash');reference=d.get('reference','').strip() or 'OFF-'+secrets.token_hex(5).upper()
     except (ValueError,TypeError,AttributeError):return self.send({'error':'Payment details are invalid'},400)
     if method not in ('Cash','Bank transfer','Card','Other') or not math.isfinite(amount) or amount<=0:return self.send({'error':'Choose a valid offline method and positive amount'},400)
     c.execute('begin immediate')
     fee=c.execute('select * from fees where id=?',(fee_id,)).fetchone()
     if not fee or amount>fee['amount']-fee['paid']:c.rollback();return self.send({'error':'Payment exceeds the outstanding fee amount'},400)
     try:
      pid=c.execute("insert into payments(fee_id,user_id,amount,method,status,reference,created) values(?,?,?,?,'Paid',?,?)",(fee_id,fee['user_id'],amount,'Offline: '+method,reference,now)).lastrowid
      c.execute("update fees set paid=paid+?,status=case when paid+?>=amount then 'Paid' else 'Partially Paid' end,ref=? where id=?",(amount,amount,reference,fee_id));audit(c,uid,'payment',pid,'Offline payment',method);c.commit();return self.send({'ok':True,'payment_id':pid,'reference':reference})
     except sqlite3.IntegrityError:c.rollback();return self.send({'error':'Payment reference already exists'},409)
    if p=='/api/admin/workers':
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     name=d.get('name','').strip();role=d.get('role','').strip();contact=d.get('contact','').strip();joined=d.get('joined','');
     try:salary=float(d.get('salary',0));datetime.date.fromisoformat(joined)
     except (TypeError,ValueError):return self.send({'error':'Salary or joining date is invalid'},400)
     if not name or not role or not math.isfinite(salary) or salary<0:return self.send({'error':'Name, role and non-negative salary are required'},400)
     cur=c.execute('insert into workers(name,role,salary,paid_month,contact,joined,status) values(?,?,?,NULL,?,?,?)',(name,role,salary,contact,joined,'Active'));wid=cur.lastrowid;code='WK-'+str(wid).zfill(4);c.execute('update workers set worker_code=? where id=?',(code,wid));audit(c,uid,'worker',wid,'Created',code);c.commit();return self.send({'ok':True,'id':wid,'worker_code':code})
    if p=='/api/admin/worker-attendance':
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     try:worker_id=int(d.get('worker_id'));day=datetime.date.fromisoformat(d.get('day','')).isoformat();status=d.get('status');note=d.get('note','')
     except (ValueError,TypeError):return self.send({'error':'Worker attendance details are invalid'},400)
     if status not in ('Present','Absent','On Leave') or not isinstance(note,str) or len(note)>500:return self.send({'error':'Choose Present, Absent or On Leave'},400)
     try:c.execute('insert into worker_attendance(worker_id,day,status,note,actor_id,created) values(?,?,?,?,?,?) on conflict(worker_id,day) do update set status=excluded.status,note=excluded.note,actor_id=excluded.actor_id,created=excluded.created',(worker_id,day,status,note.strip(),uid,now));audit(c,uid,'worker',worker_id,'Attendance',day+': '+status);c.commit();return self.send({'ok':True})
     except sqlite3.IntegrityError:return self.send({'error':'Worker not found'},404)
    if p=='/api/admin/worker-leaves':
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     try:worker_id=int(d.get('worker_id'));start=datetime.date.fromisoformat(d.get('start_date',''));end=datetime.date.fromisoformat(d.get('end_date',''));reason=d.get('reason','').strip();status=d.get('status','Approved')
     except (ValueError,TypeError,AttributeError):return self.send({'error':'Worker leave details are invalid'},400)
     if start>end or not reason or status not in ('Pending','Approved','Rejected'):return self.send({'error':'Leave dates, reason or status are invalid'},400)
     cur=c.execute('insert into worker_leaves(worker_id,start_date,end_date,reason,status,reviewer_id,created) values(?,?,?,?,?,?,?)',(worker_id,start.isoformat(),end.isoformat(),reason,status,uid,now));audit(c,uid,'worker',worker_id,'Leave',f'{start} to {end}: {status}');c.commit();return self.send({'ok':True,'id':cur.lastrowid})
    if p=='/api/admin/worker-salary-payment':
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     try:worker_id=int(d.get('worker_id'));month=d.get('month','');datetime.datetime.strptime(month,'%Y-%m');amount=round(float(d.get('amount')),2);method=d.get('method','Bank transfer');reference=d.get('reference','').strip() or 'SAL-'+secrets.token_hex(5).upper()
     except (TypeError,ValueError,AttributeError):return self.send({'error':'Salary payment details are invalid'},400)
     worker=c.execute("select salary from workers where id=? and status='Active'",(worker_id,)).fetchone();paid=c.execute('select coalesce(sum(amount),0) from worker_salary_payments where worker_id=? and month=?',(worker_id,month)).fetchone()[0]
     if not worker or not math.isfinite(amount) or amount<=0 or amount>worker['salary']-paid:return self.send({'error':'Payment exceeds the worker salary balance'},400)
     try:cur=c.execute('insert into worker_salary_payments(worker_id,month,amount,method,reference,paid_at,actor_id) values(?,?,?,?,?,?,?)',(worker_id,month,amount,method,reference,now,uid));audit(c,uid,'worker',worker_id,'Salary payment',reference);c.commit();return self.send({'ok':True,'payment_id':cur.lastrowid})
     except sqlite3.IntegrityError:return self.send({'error':'Salary reference already exists'},409)
    if p=='/api/admin/inventory':
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     try:name=d.get('item','').strip();qty=float(d.get('quantity'));minimum=float(d.get('minimum_stock',0));price=float(d.get('purchase_price',0));unit=d.get('unit','').strip()
     except (TypeError,ValueError,AttributeError):return self.send({'error':'Inventory values are invalid'},400)
     if not name or not unit or any(not math.isfinite(x) for x in (qty,minimum,price)) or qty<0 or minimum<0 or price<0:return self.send({'error':'Item, unit and non-negative stock values are required'},400)
     try:
      cur=c.execute('insert into inventory(item,quantity,unit,threshold,category,minimum_stock,purchase_price,supplier_id,expiry_date,storage_location) values(?,?,?,?,?,?,?,?,?,?)',(name,qty,unit,minimum,d.get('category','Raw material'),minimum,price,d.get('supplier_id') or None,d.get('expiry_date') or None,d.get('storage_location','')));iid=cur.lastrowid
      if qty:c.execute("insert into inventory_transactions(inventory_id,transaction_type,quantity,unit_price,supplier_id,actor_id,note,created) values(?,'Opening stock',?,?,?,?,?,?)",(iid,qty,price,d.get('supplier_id') or None,uid,'Opening balance',now))
      audit(c,uid,'inventory',iid,'Created',name);c.commit();return self.send({'ok':True,'id':iid})
     except sqlite3.IntegrityError:c.rollback();return self.send({'error':'Item or supplier is invalid or item already exists'},409)
    if p=='/api/admin/inventory/transaction':
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     try:item_id=int(d.get('inventory_id'));qty=float(d.get('quantity'));kind=d.get('type');price=float(d.get('unit_price',0));supplier_id=d.get('supplier_id') or None
     except (TypeError,ValueError):return self.send({'error':'Stock transaction values are invalid'},400)
     if kind not in ('Stock-in','Stock-out','Consumption','Wastage') or not math.isfinite(qty) or qty<=0 or not math.isfinite(price) or price<0:return self.send({'error':'Transaction type, positive quantity and valid price are required'},400)
     delta=qty if kind=='Stock-in' else -qty
     try:
      c.execute('begin immediate');cur=c.execute('update inventory set quantity=quantity+? where id=? and quantity+?>=0',(delta,item_id,delta))
      if cur.rowcount!=1:c.rollback();return self.send({'error':'Item not found or stock would become negative'},400)
      tid=c.execute('insert into inventory_transactions(inventory_id,transaction_type,quantity,unit_price,supplier_id,actor_id,note,created) values(?,?,?,?,?,?,?,?)',(item_id,kind,qty,price,supplier_id,uid,d.get('note',''),now)).lastrowid;audit(c,uid,'inventory',item_id,kind,str(qty));c.commit();return self.send({'ok':True,'transaction_id':tid})
     except sqlite3.IntegrityError:c.rollback();return self.send({'error':'Inventory transaction could not be recorded'},400)
    if p=='/api/admin/suppliers':
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     name=d.get('name','').strip();contact=d.get('contact','');email=d.get('email','');phone=d.get('phone','');address=d.get('address','');items=d.get('items',[])
     if not name or len(name)>150 or not all(isinstance(x,str) for x in (contact,email,phone,address)) or not isinstance(items,list):return self.send({'error':'Supplier fields are invalid'},400)
     try:
      cur=c.execute('insert into suppliers(name,contact,email,phone,address,status,created) values(?,?,?,?,?,?,?)',(name,contact.strip(),email.strip(),phone.strip(),address.strip(),'Active',now));sid=cur.lastrowid
      for item in items:
       if isinstance(item,str) and item.strip():c.execute('insert or ignore into supplier_items(supplier_id,item_name) values(?,?)',(sid,item.strip()))
      audit(c,uid,'supplier',sid,'Created',name);c.commit();return self.send({'ok':True,'id':sid})
     except sqlite3.IntegrityError:return self.send({'error':'Supplier name already exists'},409)
    if p=='/api/admin/purchases':
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     items=d.get('items')
     if not isinstance(items,list) or not items:return self.send({'error':'Add at least one purchase item'},400)
     try:
      supplier_id=int(d.get('supplier_id'));order_date=datetime.date.fromisoformat(d.get('order_date') or today).isoformat();expected=d.get('expected_delivery') or None;status=d.get('status','Draft');total=0;priced=[]
      if expected:datetime.date.fromisoformat(expected)
      if status not in ('Draft','Ordered') or d.get('payment_status','Unpaid') not in ('Unpaid','Partial','Paid') or not c.execute('select 1 from suppliers where id=? and status=\'Active\'',(supplier_id,)).fetchone():raise ValueError()
      for item in items:
       name=item.get('item_name','').strip();unit=item.get('unit','').strip();qty=float(item.get('ordered_qty'));price=float(item.get('unit_price'));iid=int(item['inventory_id']) if item.get('inventory_id') else None
       if not name or not unit or not math.isfinite(qty) or qty<=0 or not math.isfinite(price) or price<0 or (iid and not c.execute('select 1 from inventory where id=?',(iid,)).fetchone()):raise ValueError()
       total+=qty*price;priced.append((iid,name,item.get('category','Raw material'),unit,qty,price))
      cur=c.execute('insert into purchase_orders(supplier_id,order_date,expected_delivery,status,payment_status,total,note,created) values(?,?,?,?,?,?,?,?)',(supplier_id,order_date,expected,status,d.get('payment_status','Unpaid'),round(total,2),d.get('note',''),now));poid=cur.lastrowid
      for vals in priced:
       c.execute('insert into purchase_order_items(order_id,inventory_id,item_name,category,unit,ordered_qty,unit_price) values(?,?,?,?,?,?,?)',(poid,*vals));c.execute('insert or ignore into supplier_items(supplier_id,item_name,unit,last_price) values(?,?,?,?)',(supplier_id,vals[1],vals[3],vals[5]))
      audit(c,uid,'purchase_order',poid,'Created',status);c.commit();return self.send({'ok':True,'id':poid,'total':round(total,2)})
     except (ValueError,TypeError,KeyError,sqlite3.IntegrityError):c.rollback();return self.send({'error':'Supplier, dates or purchase line items are invalid'},400)
    if p.startswith('/api/admin/purchases/') and p.endswith('/receive'):
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     try:poid=int(p.split('/')[-2]);received=d.get('items',[])
     except (ValueError,TypeError):return self.send({'error':'Purchase order id is invalid'},400)
     if not isinstance(received,list) or not received:return self.send({'error':'Enter received quantities'},400)
     c.execute('begin immediate');po=c.execute('select * from purchase_orders where id=?',(poid,)).fetchone()
     if not po or po['status'] not in ('Ordered','Partially Received'):c.rollback();return self.send({'error':'Only ordered purchase orders can be received'},400)
     try:
      for entry in received:
       line=c.execute('select * from purchase_order_items where id=? and order_id=?',(int(entry['line_id']),poid)).fetchone();qty=float(entry['quantity'])
       if not line or not math.isfinite(qty) or qty<=0 or qty>line['ordered_qty']-line['received_qty']:raise ValueError()
       iid=line['inventory_id']
       if not iid:
        existing=c.execute('select id from inventory where item=?',(line['item_name'],)).fetchone()
        if existing:iid=existing['id']
        else:iid=c.execute('insert into inventory(item,quantity,unit,threshold,category,minimum_stock,purchase_price,supplier_id) values(?,0,?,0,?,0,?,?)',(line['item_name'],line['unit'],line['category'],line['unit_price'],po['supplier_id'])).lastrowid
       c.execute('update inventory set quantity=quantity+?,supplier_id=?,purchase_price=? where id=?',(qty,po['supplier_id'],line['unit_price'],iid));c.execute('update purchase_order_items set inventory_id=?,received_qty=received_qty+? where id=?',(iid,qty,line['id']));c.execute("insert into inventory_transactions(inventory_id,transaction_type,quantity,unit_price,supplier_id,purchase_order_id,actor_id,note,created) values(?,'Purchase receipt',?,?,?,?,?,?,?)",(iid,qty,line['unit_price'],po['supplier_id'],poid,uid,'PO receipt',now))
      open_count=c.execute('select count(*) from purchase_order_items where order_id=? and received_qty<ordered_qty',(poid,)).fetchone()[0];new_status='Received' if open_count==0 else 'Partially Received';c.execute('update purchase_orders set status=? where id=?',(new_status,poid));audit(c,uid,'purchase_order',poid,'Received',new_status);c.commit();return self.send({'ok':True,'status':new_status})
     except (ValueError,TypeError,KeyError,sqlite3.IntegrityError):c.rollback();return self.send({'error':'Received quantity is invalid or exceeds the order'},400)
    if p.startswith('/api/admin/complaints/') and p.endswith('/notes'):
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     try:rid=int(p.split('/')[-2]);body=d.get('body','').strip()
     except (ValueError,AttributeError):return self.send({'error':'Complaint note is invalid'},400)
     if not body or len(body)>2000:return self.send({'error':'Internal note must contain 1 to 2000 characters'},400)
     if not c.execute("select 1 from requests where id=? and kind='Complaint'",(rid,)).fetchone():return self.send({'error':'Complaint not found'},404)
     c.execute("insert into complaint_activity(request_id,actor_id,activity_type,body,visibility,created) values(?,?,'Internal note',?,'internal',?)",(rid,uid,body,now));c.commit();return self.send({'ok':True})
    if p.startswith('/api/complaints/') and p.endswith('/responses'):
     if u['role']!='student':return self.send({'error':'Student access is required'},403)
     try:rid=int(p.split('/')[-2]);body=d.get('body','').strip()
     except (ValueError,AttributeError):return self.send({'error':'Complaint response is invalid'},400)
     if not body or len(body)>2000 or not c.execute("select 1 from requests where id=? and user_id=? and kind='Complaint'",(rid,uid)).fetchone():return self.send({'error':'Complaint not found or response is empty'},404)
     c.execute("insert into complaint_activity(request_id,actor_id,activity_type,body,visibility,created) values(?,?,'Student response',?,'student',?)",(rid,uid,body,now));c.commit();return self.send({'ok':True})
    if p=='/api/book':
     if u['role']!='student':return self.send({'error':'Only students can book meals'},403)
     try:menu_id=int(d.get('menu_id'))
     except (ValueError,TypeError):return self.send({'error':'Meal id is invalid'},400)
     try:create_booking(c,uid,menu_id); return self.send({'ok':True,'message':'Meal reserved'})
     except ValueError as e:return self.send({'error':str(e)},400)
     except sqlite3.IntegrityError:return self.send({'error':'You already reserved this meal'},409)
    if p=='/api/cancel':
     if u['role']!='student':return self.send({'error':'Only students can cancel bookings'},403)
     try:booking_id=int(d.get('id'))
     except (ValueError,TypeError):return self.send({'error':'Booking id is invalid'},400)
     c.execute('begin immediate'); b=c.execute('select b.id,m.deadline from bookings b join menus m on m.id=b.menu_id where b.id=? and b.user_id=? and b.status="booked"',(booking_id,uid)).fetchone()
     if not b:c.rollback();return self.send({'error':'Booking not found'},404)
     if parse_local_datetime(b['deadline'])<datetime.datetime.now():c.rollback(); return self.send({'error':'Cancellation deadline has passed'},400)
     cur=c.execute("update bookings set status='cancelled' where id=? and status='booked'",(b['id'],))
     if cur.rowcount!=1:c.rollback();return self.send({'error':'Booking is already cancelled'},409)
     c.commit(); return self.send({'ok':True})
    if p=='/api/request':
     if u['role']!='student':return self.send({'error':'Student access is required'},403)
     if d.get('kind') not in ('Leave','Complaint','Attendance correction'):return self.send({'error':'Invalid request type'},400)
     message=d.get('message')
     if not isinstance(message,str) or not message.strip() or len(message)>2000:return self.send({'error':'Enter a message up to 2000 characters'},400)
     c.execute('insert into requests(user_id,kind,message,created) values(?,?,?,?)',(uid,d['kind'],message.strip(),now)); c.commit(); return self.send({'ok':True})
    if p=='/api/attendance/correction':
     if u['role']!='student':return self.send({'error':'Student access is required'},403)
     try:menu_id=int(d.get('menu_id'))
     except (ValueError,TypeError):return self.send({'error':'Meal id is invalid'},400)
     menu=c.execute('select * from menus where id=?',(menu_id,)).fetchone(); action=d.get('action')
     reason=d.get('reason')
     if not menu or menu['date']>today or menu['date']<(datetime.date.today()-datetime.timedelta(days=30)).isoformat() or action not in ('add','remove') or not isinstance(reason,str) or not reason.strip():return self.send({'error':'Select a recent meal, correction and reason'},400)
     message=json.dumps({'menu_id':menu['id'],'action':action,'reason':reason.strip(),'meal':menu['meal'],'date':menu['date']})
     c.execute("insert into requests(user_id,kind,message,created) values(?,'Attendance correction',?,?)",(uid,message,now)); c.commit(); return self.send({'ok':True})
    if p=='/api/leave':
     if u['role']!='student':return self.send({'error':'Student access is required'},403)
     try:
      start=datetime.date.fromisoformat(d.get('start_date',''));end=datetime.date.fromisoformat(d.get('end_date',''));meals=d.get('meals');reason=d.get('reason','').strip()
      if start>end or not isinstance(meals,list) or not meals or any(m not in ('Breakfast','Lunch','Snacks','Dinner') for m in meals) or not reason or len(reason)>1000:raise ValueError()
     except (ValueError,TypeError,AttributeError):return self.send({'error':'Enter valid dates, affected meals and a short reason'},400)
     c.execute("insert into requests(user_id,kind,message,created) values(?,'Leave',?,?)",(uid,reason,now));request_id=c.execute('select last_insert_rowid()').fetchone()[0]
     c.execute('insert into leave_details(request_id,start_date,end_date,meals,last_minute) values(?,?,?,?,?)',(request_id,start.isoformat(),end.isoformat(),json.dumps(meals),int(bool(d.get('last_minute')))));c.commit();return self.send({'ok':True,'request_id':request_id})
    if p=='/api/complaints':
     if u['role']!='student':return self.send({'error':'Student access is required'},403)
     title=d.get('title');description=d.get('description');category=d.get('category','Other');anonymous=bool(d.get('anonymous'))
     enabled=c.execute("select value from settings where key='anonymous_feedback'").fetchone()[0]=='true'
     if anonymous and not enabled:return self.send({'error':'Anonymous feedback is disabled by the institution'},400)
     if not isinstance(title,str) or not title.strip() or len(title)>120 or not isinstance(description,str) or not description.strip() or len(description)>2000 or category not in ('Food quality','Hygiene','Staff','Billing','Other'):return self.send({'error':'Provide a valid category, title and description'},400)
     photo=None;encoded=d.get('photo_data')
     if encoded:
      try:
       if not isinstance(encoded,str) or ',' not in encoded:raise ValueError()
       header,payload=encoded.split(',',1);mime=header[5:].split(';',1)[0].lower()
       if mime not in ('image/png','image/jpeg','image/webp') or not header.endswith(';base64'):raise ValueError()
       raw=base64.b64decode(payload,validate=True)
       if len(raw)>1024*1024:return self.send({'error':'Photo must be under 1 MB'},400)
       valid=(mime=='image/png' and raw.startswith(b'\x89PNG\r\n\x1a\n')) or (mime=='image/jpeg' and raw.startswith(b'\xff\xd8\xff')) or (mime=='image/webp' and len(raw)>=12 and raw.startswith(b'RIFF') and raw[8:12]==b'WEBP')
       if not valid:return self.send({'error':'Photo content does not match PNG, JPG or WEBP file type'},400)
       photo=raw
      except Exception:return self.send({'error':'Photo data is invalid'},400)
     msg=description.strip();c.execute("insert into requests(user_id,kind,message,created) values(?,'Complaint',?,?)",(uid,msg,now));request_id=c.execute('select last_insert_rowid()').fetchone()[0]
     c.execute('insert into complaint_details(request_id,category,title,description,photo,anonymous) values(?,?,?,?,?,?)',(request_id,category,title.strip(),description.strip(),photo,int(anonymous)));c.commit();return self.send({'ok':True,'complaint_id':f'SM-{request_id:06d}'})
    if p=='/api/food/items':
     if u['role'] not in ('admin','manager','staff'):return self.send({'error':'Vendor or manager access is required'},403)
     try:
      name=d.get('name');price=float(d.get('price'));menu_id=int(d['menu_id']) if d.get('menu_id') else None;category=d.get('category','Food Court');available=int(bool(d.get('available',True)));ingredients=d.get('ingredients','');dietary=d.get('dietary','Veg');jain=int(bool(d.get('jain')));allergens=d.get('allergens','')
      if not isinstance(name,str) or not name.strip() or not math.isfinite(price) or price<0 or category not in ('Menu','Food Court') or dietary not in ('Veg','Non-veg','Vegan','Jain') or not all(isinstance(x,str) for x in (ingredients,allergens)):raise ValueError()
      if category=='Menu' and not menu_id:raise ValueError()
      cur=c.execute('insert into food_items(menu_id,name,price,available,ingredients,dietary,jain,allergens,vendor_id,category) values(?,?,?,?,?,?,?,?,?,?)',(menu_id,name.strip(),price,available,ingredients.strip(),dietary,jain,allergens.strip(),uid,category));c.commit();return self.send({'ok':True,'id':cur.lastrowid})
     except (TypeError,ValueError,sqlite3.IntegrityError):return self.send({'error':'Food item details or menu are invalid'},400)
    if p=='/api/orders':
     if u['role']!='student':return self.send({'error':'Student access is required'},403)
     items=d.get('items')
     if not isinstance(items,list) or not items or len(items)>20:return self.send({'error':'Choose one or more food items'},400)
     try:
      c.execute('begin immediate');priced=[];total=0
      for row in items:
       item=c.execute("select * from food_items where id=? and category='Food Court' and available=1",(int(row['item_id']),)).fetchone();qty=int(row['quantity'])
       if not item or qty<1 or qty>20:raise ValueError('Item unavailable or quantity is invalid')
       priced.append((item,qty));total+=item['price']*qty
      cur=c.execute("insert into food_orders(user_id,total,status,payment_status,created,updated,order_type) values(?,?,'Pending','Pending',?,?,'FoodCourt')",(uid,round(total,2),now,now));order_id=cur.lastrowid
      for item,qty in priced:c.execute('insert into food_order_items(order_id,item_id,quantity,unit_price) values(?,?,?,?)',(order_id,item['id'],qty,item['price']))
      c.commit();return self.send({'id':order_id,'total':round(total,2),'status':'Pending','payment_status':'Pending'})
     except (ValueError,TypeError,KeyError,sqlite3.IntegrityError) as e:c.rollback();return self.send({'error':str(e)},400)
    if p.startswith('/api/orders/') and p.endswith('/pay-demo'):
     if u['role']!='student':return self.send({'error':'Student access is required'},403)
     try:result=process_food_payment(c,int(p.split('/')[-2]),uid,bool(secrets.randbelow(2)));return self.send(result)
     except (ValueError,TypeError) as e:return self.send({'error':str(e)},400)
    if p=='/api/admin/settings':
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     for key in ('live_queue','anonymous_feedback'):
      if key in d and d[key] in (True,False,'true','false'):c.execute('insert into settings(key,value) values(?,?) on conflict(key) do update set value=excluded.value',(key,str(d[key]).lower()))
     if 'default_capacity' in d:
      try:
       capacity=int(d['default_capacity'])
       if capacity<1 or capacity>10000:raise ValueError()
       c.execute("insert into settings(key,value) values('default_capacity',?) on conflict(key) do update set value=excluded.value",(str(capacity),))
      except (ValueError,TypeError):return self.send({'error':'Capacity must be from 1 to 10000'},400)
     if 'booking_deadline_hours' in d:
      try:
       hours=int(d['booking_deadline_hours'])
       if hours<0 or hours>72:raise ValueError()
       c.execute("insert into settings(key,value) values('booking_deadline_hours',?) on conflict(key) do update set value=excluded.value",(str(hours),))
      except (ValueError,TypeError):return self.send({'error':'Deadline hours must be from 0 to 72'},400)
     c.commit();return self.send({'ok':True})
    if p=='/api/token':
     if u['role']!='student':return self.send({'error':'Only students can request their meal token'},403)
     try: result=issue_meal_token(c,uid,int(d.get('menu_id'))); result['qr_data_uri']=qr_data_uri(result['code']); c.commit(); return self.send(result)
     except (ValueError,TypeError) as e: c.rollback(); return self.send({'error':str(e)},400)
    if p=='/api/token/redeem':
     if u['role'] not in ('staff','manager','admin'):return self.send({'error':'Staff access is required'},403)
     try:return self.send(redeem_meal_token(c,str(d.get('code','')).strip(),uid))
     except ValueError as e:return self.send({'error':str(e)},400)
    if p=='/api/attendance/manual':
     if u['role'] not in ('staff','manager','admin'):return self.send({'error':'Staff access is required'},403)
     roll=d.get('roll',''); reason=d.get('reason','Staff check-in')
     if not isinstance(roll,str) or not isinstance(reason,str) or not roll.strip() or not reason.strip() or len(reason)>200:return self.send({'error':'Roll number and a short reason are required'},400)
     try:menu_id=int(d.get('menu_id'))
     except (ValueError,TypeError):return self.send({'error':'Meal id is invalid'},400)
     student=c.execute("select * from users where roll=? and role='student' and active=1",(roll.strip(),)).fetchone(); menu=c.execute('select * from menus where id=?',(menu_id,)).fetchone()
     if not student or not menu:return self.send({'error':'Choose a valid student and meal'},404)
     if menu['date']!=today:return self.send({'error':'Manual attendance is only open for today’s meals'},400)
     try: record_attendance(c,student['id'],menu['id'],'manual',uid,reason.strip()); c.commit(); return self.send({'ok':True})
     except sqlite3.IntegrityError:return self.send({'error':'Attendance is already recorded for this student and meal'},409)
    if p=='/api/payment':
     if u['role']!='student':return self.send({'error':'Student access is required'},403)
     try:
      payment=create_demo_payment(c,int(d.get('fee_id')),uid,float(d.get('amount',0)),now)
     except (TypeError,ValueError) as e:return self.send({'error':str(e)},400)
     return self.send({'id':payment['id'],'amount':payment['amount'],'status':payment['status'],'reference':payment['reference'],'method':payment['method'],'demo_mode':True})
    if p=='/api/admin/students':
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     name=d.get('name');roll=d.get('roll');email=d.get('email');password=d.get('password','mess123')
     if not all(isinstance(x,str) and x.strip() for x in (name,roll,email,password)):return self.send({'error':'Name, roll, email and password are required'},400)
     if len(password)<8 or len(password)>1024:return self.send({'error':'Password must have 8 to 1024 characters'},400)
     try:
       cur=c.execute("insert into users(name,email,password,role,roll,department,academic_year,hostel,room,phone,mess_status,active) values(?,?,?,'student',?,?,?,?,?,?,?,1)",(name.strip(),email.strip(),hashed(password),roll.strip(),d.get('department',''),d.get('academic_year',''),d.get('hostel',''),d.get('room',''),d.get('phone',''),'Active' if d.get('mess_status','Active')=='Active' else 'Inactive'));audit(c,uid,'student',cur.lastrowid,'Created',roll.strip());c.commit();return self.send({'ok':True,'id':cur.lastrowid})
     except sqlite3.IntegrityError:return self.send({'error':'Email or roll number already exists'},409)
    if p=='/api/admin/fee' and u['role'] in ('admin','manager'):
     try:
      amount=round(float(d.get('amount',0)),2); month=d.get('month',''); datetime.datetime.strptime(month,'%Y-%m')
      student=c.execute("select id from users where role='student' and active=1 and roll=?",(d.get('roll','').strip(),)).fetchone()
      if not student or not math.isfinite(amount) or amount<=0: return self.send({'error':'Choose a student roll number and a positive finite fee amount'},400)
      prior=c.execute('select paid from fees where user_id=? and month=?',(student['id'],month)).fetchone()
      if prior and amount<prior['paid']:return self.send({'error':'New fee amount cannot be lower than the amount already paid'},400)
      c.execute('''insert into fees(user_id,month,amount,paid,status) values(?,?,?,0,'Pending')
        on conflict(user_id,month) do update set amount=excluded.amount,status=case when fees.paid>=excluded.amount then 'Paid' when fees.paid>0 then 'Partially Paid' else 'Pending' end''',(student['id'],month,amount)); c.commit(); return self.send({'ok':True})
     except (ValueError,TypeError,AttributeError):return self.send({'error':'Enter a valid YYYY-MM month and fee amount'},400)
    if p=='/api/refund':
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     try:create_refund(c,int(d.get('payment_id')),uid,float(d.get('amount')),d.get('reason',''))
     except (ValueError,TypeError,AttributeError) as e:return self.send({'error':str(e)},400)
     return self.send({'ok':True,'status':'Refunded or partially refunded'})
    if p.startswith('/api/payment/') and p.endswith('/confirm-demo'):
     if u['role']!='student':return self.send({'error':'Student access is required'},403)
     try:
       payment=simulate_demo_payment(c,int(p.split('/')[-2]),uid,secrets.randbelow(2))
       return self.send({'id':payment['id'],'status':payment['status'],'reference':payment['reference'],'amount':payment['amount'],'method':payment['method'],'demo_mode':True})
     except (ValueError,TypeError) as e:return self.send({'error':str(e)},400)
    if p=='/api/menu' and u['role'] in ('admin','manager'):
     try:
      day=datetime.date.fromisoformat(d.get('date',''));hours=int(c.execute("select value from settings where key='booking_deadline_hours'").fetchone()[0]);default_deadline=(datetime.datetime.combine(day,datetime.time.min)-datetime.timedelta(hours=hours)).isoformat();deadline=parse_local_datetime(d.get('deadline') or default_deadline);capacity=int(d.get('capacity',c.execute("select value from settings where key='default_capacity'").fetchone()[0])); meal=d.get('meal'); items=d.get('items')
      if day<datetime.date.today() or deadline<datetime.datetime.now() or deadline.date()>day or meal not in ('Breakfast','Lunch','Snacks','Dinner') or not isinstance(items,str) or not items.strip() or len(items)>1000 or capacity<1 or capacity>10000:return self.send({'error':'Provide a future/current date, valid meal, menu, deadline and capacity'},400)
      c.execute('insert into menus(date,meal,items,capacity,deadline) values(?,?,?,?,?)',(day.isoformat(),meal,items.strip(),capacity,deadline.isoformat())); c.commit(); return self.send({'ok':True})
     except sqlite3.IntegrityError:return self.send({'error':'A menu already exists for that date and meal'},409)
     except (ValueError,TypeError,KeyError):return self.send({'error':'Menu date or deadline is invalid'},400)
    if p in ('/api/menu','/api/notice','/api/expense','/api/inventory','/api/admin/fee') and u['role'] not in ('admin','manager'):
     return self.send({'error':'Manager access is required'},403)
    if p=='/api/notice' and u['role'] in ('admin','manager'):
     title=d.get('title'); body=d.get('body');audience=d.get('audience','All');expires=d.get('expires')
     if not isinstance(title,str) or not title.strip() or len(title)>120 or not isinstance(body,str) or not body.strip() or len(body)>2000 or audience not in ('All','student','staff','manager','admin'):return self.send({'error':'Enter a title, message and valid audience'},400)
     if expires:
      try:datetime.date.fromisoformat(expires)
      except (ValueError,TypeError):return self.send({'error':'Expiry must be an ISO date'},400)
     c.execute('insert into notices(title,body,created,expires,audience,status) values(?,?,?,?,?,?)',(title.strip(),body.strip(),now,expires,audience,'Published')); c.commit(); return self.send({'ok':True})
    if p=='/api/expense' and u['role'] in ('admin','manager'):
     try:category=d.get('category'); amount=float(d.get('amount')); note=d.get('note','')
     except (TypeError,ValueError):return self.send({'error':'Enter a valid expense amount'},400)
     if not isinstance(category,str) or not category.strip() or len(category)>100 or not math.isfinite(amount) or amount<=0 or not isinstance(note,str) or len(note)>1000:return self.send({'error':'Expense category and a positive finite amount are required'},400)
     cur=c.execute("insert into expenses(category,amount,note,created,status,updated) values(?,?,?,?,'Pending',?)",(category.strip(),amount,note.strip(),now,now));audit(c,uid,'expense',cur.lastrowid,'Created','Pending approval');c.commit(); return self.send({'ok':True,'id':cur.lastrowid,'status':'Pending'})
    if p=='/api/inventory' and u['role'] in ('admin','manager'):
     try:update_inventory(c,int(d.get('id')),float(d.get('delta')),u['id']); return self.send({'ok':True})
     except (ValueError,TypeError,sqlite3.IntegrityError):return self.send({'error':'Invalid stock update or insufficient stock'},400)
    return self.send({'error':'Not found or not allowed'},404)
 def do_PUT(self):
    c=connect()
    try:return self.handle_put(c)
    finally:c.close()
 def handle_put(self,c):
    p=urlparse(self.path).path; u=self.user(); d=self.body()
    if p.startswith('/api/managed-menus/'):
     if not u or u['role'] not in ('admin','manager','staff'):return self.send({'error':'Menu management is available to staff and managers'},403)
     try:mid=int(p.rsplit('/',1)[1])
     except ValueError:return self.send({'error':'Invalid menu'},400)
     row=c.execute('select * from menus where id=?',(mid,)).fetchone()
     if not row:return self.send({'error':'Menu not found'},404)
     try:
      with c:
       if 'archived' in d:
        archived=bool(d['archived'])
        if archived and c.execute("select 1 from bookings where menu_id=? and status='booked'",(mid,)).fetchone():
         return self.send({'error':'This meal has active bookings. Cancel them before removing the menu.'},409)
        c.execute('update menus set archived=? where id=?',(int(archived),mid))
       else:
        values=menu_schedule.details(d)
        booked=c.execute("select count(*) from bookings where menu_id=? and status='booked'",(mid,)).fetchone()[0]
        if booked and (values[0]!=row['date'] or values[1]!=row['meal'] or values[3]<booked):
         return self.send({'error':'Booked meals must keep their date and meal type, with enough capacity for existing bookings.'},409)
        c.execute('update menus set date=?,meal=?,items=?,capacity=?,deadline=? where id=?',(*values,mid))
      return self.send({'ok':True})
     except ValueError as e:return self.send({'error':str(e)},400)
     except sqlite3.IntegrityError:return self.send({'error':'A menu already exists for this date and meal'},409)
    if p.startswith('/api/admin/expenses/') and p.endswith('/review') and u and u['role'] in ('admin','manager'):
     try:eid=int(p.split('/')[-2]);status=d.get('status')
     except (ValueError,TypeError):return self.send({'error':'Expense review details are invalid'},400)
     if status not in ('Approved','Rejected'):return self.send({'error':'Expense review must be Approved or Rejected'},400)
     cur=c.execute("update expenses set status=?,approved_by=?,reviewed_at=?,updated=? where id=? and status='Pending'",(status,u['id'],datetime.datetime.now().isoformat(),datetime.datetime.now().isoformat(),eid))
     if cur.rowcount!=1:return self.send({'error':'Only a pending expense can be reviewed'},409)
     audit(c,u['id'],'expense',eid,status);c.commit();return self.send({'ok':True,'status':status})
    if p.startswith('/api/admin/expense-anomalies/') and u and u['role'] in ('admin','manager'):
     try:aid=int(p.rsplit('/',1)[1]);status=d.get('review_status')
     except (ValueError,TypeError):return self.send({'error':'Anomaly review details are invalid'},400)
     if status not in ('Reviewed','Not anomalous'):return self.send({'error':'Choose Reviewed or Not anomalous'},400)
     cur=c.execute('update expense_anomalies set review_status=?,reviewed_by=?,reviewed_at=? where id=?',(status,u['id'],datetime.datetime.now().isoformat(),aid))
     if cur.rowcount!=1:return self.send({'error':'Expense anomaly not found'},404)
     audit(c,u['id'],'expense_anomaly',aid,status);c.commit();return self.send({'ok':True})
    if p.startswith('/api/admin/expenses/') and u and u['role'] in ('admin','manager'):
     try:eid=int(p.rsplit('/',1)[1]);category=d.get('category');amount=round(float(d.get('amount')),2);note=d.get('note','');receipt,receipt_type=decode_receipt(d.get('receipt_data')) if 'receipt_data' in d else (None,None)
     except (ValueError,TypeError,base64.binascii.Error) as e:return self.send({'error':str(e) or 'Expense details are invalid'},400)
     allowed=('Groceries','Vegetables','Dairy','Gas','Electricity','Salaries','Repairs','Maintenance','Miscellaneous')
     if category not in allowed or not math.isfinite(amount) or amount<=0 or not isinstance(note,str) or len(note)>1000:return self.send({'error':'Expense details are invalid'},400)
     try:
      if 'receipt_data' in d:cur=c.execute("update expenses set category=?,amount=?,note=?,receipt=?,receipt_type=?,status='Pending',approved_by=null,reviewed_at=null,updated=? where id=? and status in ('Pending','Rejected')",(category,amount,note.strip(),receipt,receipt_type,datetime.datetime.now().isoformat(),eid))
      else:cur=c.execute("update expenses set category=?,amount=?,note=?,status='Pending',approved_by=null,reviewed_at=null,updated=? where id=? and status in ('Pending','Rejected')",(category,amount,note.strip(),datetime.datetime.now().isoformat(),eid))
      if cur.rowcount!=1:return self.send({'error':'Expense not found or already approved'},409)
      audit(c,u['id'],'expense',eid,'Edited');c.commit();return self.send({'ok':True})
     except sqlite3.IntegrityError:return self.send({'error':'Expense could not be saved'},400)
    if p=='/api/profile' and u and u['role']=='student':
     email=d.get('email',u['email']);phone=d.get('phone',u.get('phone',''))
     if not isinstance(email,str) or '@' not in email or len(email)>254 or not isinstance(phone,str) or len(phone)>30:return self.send({'error':'Enter a valid email and phone number'},400)
     try:c.execute('update users set email=?,phone=? where id=?',(email.strip(),phone.strip(),u['id']));c.commit();return self.send({'ok':True})
     except sqlite3.IntegrityError:return self.send({'error':'Email is already in use'},409)
    if p.startswith('/api/admin/students/') and u and u['role'] in ('admin','manager'):
     try:
      student_id=int(p.rsplit('/',1)[1]);active=int(bool(d.get('active',True)));name=d['name'];roll=d['roll'];email=d['email']
      if not all(isinstance(x,str) and x.strip() for x in (name,roll,email)):return self.send({'error':'Name, roll and email are required'},400)
      c.execute('update users set name=?,roll=?,department=?,academic_year=?,hostel=?,room=?,phone=?,email=?,mess_status=?,active=? where id=? and role=\'student\'',(name.strip(),roll.strip(),d.get('department',''),d.get('academic_year',''),d.get('hostel',''),d.get('room',''),d.get('phone',''),email.strip(),d.get('mess_status','Active'),active,student_id))
      if c.execute('select changes()').fetchone()[0]!=1:return self.send({'error':'Student not found'},404)
      audit(c,u['id'],'student',student_id,'Updated',f"{roll.strip()} active={active} mess={d.get('mess_status','Active')}")
      c.commit();return self.send({'ok':True})
     except (ValueError,TypeError,KeyError,sqlite3.IntegrityError):return self.send({'error':'Student details are invalid or duplicate'},400)
    if p.startswith('/api/admin/workers/') and u and u['role'] in ('admin','manager'):
     try:wid=int(p.rsplit('/',1)[1]);salary=float(d.get('salary'));status=d.get('status','Active');name=d.get('name','').strip();role=d.get('role','').strip();joined=datetime.date.fromisoformat(d.get('joined','')).isoformat();contact=d.get('contact','').strip()
     except (ValueError,TypeError,AttributeError):return self.send({'error':'Worker details are invalid'},400)
     if not name or not role or status not in ('Active','Inactive') or not math.isfinite(salary) or salary<0:return self.send({'error':'Worker fields or salary are invalid'},400)
     cur=c.execute('update workers set name=?,role=?,salary=?,contact=?,joined=?,status=? where id=?',(name,role,salary,contact,joined,status,wid))
     if cur.rowcount!=1:return self.send({'error':'Worker not found'},404)
     audit(c,u['id'],'worker',wid,'Updated',f'{status}, salary={salary}');c.commit();return self.send({'ok':True})
    if p.startswith('/api/admin/worker-leaves/') and u and u['role'] in ('admin','manager'):
     try:leave_id=int(p.rsplit('/',1)[1]);status=d.get('status')
     except (ValueError,TypeError):return self.send({'error':'Leave id is invalid'},400)
     if status not in ('Pending','Approved','Rejected'):return self.send({'error':'Leave status is invalid'},400)
     cur=c.execute('update worker_leaves set status=?,reviewer_id=? where id=?',(status,u['id'],leave_id))
     if cur.rowcount!=1:return self.send({'error':'Worker leave not found'},404)
     c.commit();return self.send({'ok':True})
    if p.startswith('/api/admin/suppliers/') and u and u['role'] in ('admin','manager'):
     try:sid=int(p.rsplit('/',1)[1]);name=d.get('name','').strip();status=d.get('status','Active');items=d.get('items',[])
     except (ValueError,TypeError,AttributeError):return self.send({'error':'Supplier details are invalid'},400)
     if not name or status not in ('Active','Inactive') or not isinstance(items,list):return self.send({'error':'Supplier details are invalid'},400)
     try:
      cur=c.execute('update suppliers set name=?,contact=?,email=?,phone=?,address=?,status=? where id=?',(name,d.get('contact',''),d.get('email',''),d.get('phone',''),d.get('address',''),status,sid))
      if cur.rowcount!=1:return self.send({'error':'Supplier not found'},404)
      c.execute('delete from supplier_items where supplier_id=?',(sid,))
      for item in items:
       if isinstance(item,str) and item.strip():c.execute('insert or ignore into supplier_items(supplier_id,item_name) values(?,?)',(sid,item.strip()))
      audit(c,u['id'],'supplier',sid,'Updated',status);c.commit();return self.send({'ok':True})
     except sqlite3.IntegrityError:return self.send({'error':'Supplier name already exists'},409)
    if p.startswith('/api/admin/inventory/') and u and u['role'] in ('admin','manager'):
     try:iid=int(p.rsplit('/',1)[1]);name=d.get('item','').strip();qty=float(d.get('minimum_stock'));price=float(d.get('purchase_price',0));category=d.get('category','Raw material');unit=d.get('unit','').strip();supplier_id=d.get('supplier_id') or None;expiry=d.get('expiry_date') or None;location=d.get('storage_location','')
     except (ValueError,TypeError,AttributeError):return self.send({'error':'Inventory details are invalid'},400)
     if expiry:
      try:datetime.date.fromisoformat(expiry)
      except ValueError:return self.send({'error':'Expiry date must be YYYY-MM-DD'},400)
     if not name or not unit or category not in ('Raw material','Operational supply','Cleaning','Other') or not all(math.isfinite(x) and x>=0 for x in (qty,price)):return self.send({'error':'Inventory details are invalid'},400)
     try:cur=c.execute('update inventory set item=?,unit=?,threshold=?,minimum_stock=?,purchase_price=?,category=?,supplier_id=?,expiry_date=?,storage_location=? where id=?',(name,unit,qty,qty,price,category,supplier_id,expiry,location,iid))
     except sqlite3.IntegrityError:return self.send({'error':'Inventory item or supplier is invalid'},400)
     if cur.rowcount!=1:return self.send({'error':'Inventory item not found'},404)
     audit(c,u['id'],'inventory',iid,'Details updated',name);c.commit();return self.send({'ok':True})
    if p.startswith('/api/admin/purchases/') and u and u['role'] in ('admin','manager'):
     try:poid=int(p.rsplit('/',1)[1]);status=d.get('status');payment=d.get('payment_status')
     except (ValueError,TypeError):return self.send({'error':'Purchase order id is invalid'},400)
     po=c.execute('select * from purchase_orders where id=?',(poid,)).fetchone()
     if not po:return self.send({'error':'Purchase order not found'},404)
     if status is not None and status not in ('Draft','Ordered','Cancelled','Partially Received','Received'):return self.send({'error':'Purchase status is invalid'},400)
     if status=='Cancelled' and po['status'] in ('Received','Partially Received'):return self.send({'error':'Received orders cannot be cancelled'},400)
     if payment is not None and payment not in ('Unpaid','Partial','Paid'):return self.send({'error':'Payment status is invalid'},400)
     c.execute('update purchase_orders set status=coalesce(?,status),payment_status=coalesce(?,payment_status) where id=?',(status,payment,poid));audit(c,u['id'],'purchase_order',poid,'Updated',f'{status or po["status"]} / {payment or po["payment_status"]}');c.commit();return self.send({'ok':True})
    if p.startswith('/api/notices/') and u and u['role'] in ('admin','manager'):
     try:notice_id=int(p.rsplit('/',1)[1]);status=d.get('status','Published');audience=d.get('audience','All');expires=d.get('expires');title=d.get('title');body=d.get('body')
     except ValueError:return self.send({'error':'Notice id is invalid'},400)
     if status not in ('Published','Archived') or audience not in ('All','student','staff','manager','admin'):return self.send({'error':'Notice status or audience is invalid'},400)
     if title is not None and (not isinstance(title,str) or not title.strip() or len(title)>120):return self.send({'error':'Notice title is invalid'},400)
     if body is not None and (not isinstance(body,str) or not body.strip() or len(body)>2000):return self.send({'error':'Notice message is invalid'},400)
     if expires:
      try:datetime.date.fromisoformat(expires)
      except (ValueError,TypeError):return self.send({'error':'Expiry must be an ISO date'},400)
     fields=[];values=[]
     for key,val in [('title',title),('body',body),('status',status),('audience',audience),('expires',expires)]:
      if val is not None:fields.append(key+'=?');values.append(val)
     values.append(notice_id);c.execute('update notices set '+','.join(fields)+' where id=?',values)
     if c.execute('select changes()').fetchone()[0]!=1:return self.send({'error':'Notice not found'},404)
     c.commit();return self.send({'ok':True})
    if p.startswith('/api/food/items/') and u and u['role'] in ('staff','admin','manager'):
     try:
       item_id=int(p.rsplit('/',1)[1]);available=int(bool(d['available'])) if 'available' in d else None;price=float(d['price']) if 'price' in d else None
     except (ValueError,TypeError,KeyError):return self.send({'error':'Food item values are invalid'},400)
     item=c.execute('select * from food_items where id=?',(item_id,)).fetchone()
     if not item:return self.send({'error':'Food item not found'},404)
     if available is None:available=item['available']
     if u['role']=='staff' and item['vendor_id']!=u['id']:return self.send({'error':'This item belongs to another vendor'},403)
     if price is not None and (not math.isfinite(price) or price<0):return self.send({'error':'Price must be non-negative'},400)
     name=d.get('name',item['name']);ingredients=d.get('ingredients',item['ingredients']);dietary=d.get('dietary',item['dietary']);jain=int(bool(d.get('jain',item['jain'])));allergens=d.get('allergens',item['allergens']);category=d.get('category',item['category']);menu_id=d.get('menu_id',item['menu_id'])
     if not isinstance(name,str) or not name.strip() or len(name)>120 or not isinstance(ingredients,str) or not isinstance(allergens,str) or dietary not in ('Veg','Non-veg','Vegan','Jain') or category not in ('Menu','Food Court'):return self.send({'error':'Food item details are invalid'},400)
     if category=='Menu' and (not menu_id or not c.execute('select 1 from menus where id=?',(menu_id,)).fetchone()):return self.send({'error':'Menu items need a valid meal'},400)
     c.execute('update food_items set name=?,price=coalesce(?,price),available=?,ingredients=?,dietary=?,jain=?,allergens=?,category=?,menu_id=? where id=?',(name.strip(),price,available,ingredients.strip(),dietary,jain,allergens.strip(),category,menu_id,item_id));c.commit();return self.send({'ok':True})
    if p.startswith('/api/orders/') and u:
     try:order_id=int(p.rsplit('/',1)[1]);status=d.get('status')
     except (ValueError,TypeError):return self.send({'error':'Order id is invalid'},400)
     order=c.execute('select * from food_orders where id=?',(order_id,)).fetchone()
     if not order:return self.send({'error':'Order not found'},404)
     if u['role']=='student':
       if order['user_id']!=u['id'] or status!='Cancelled' or order['status']!='Pending' or order['payment_status']=='Paid':return self.send({'error':'Only an unpaid pending order can be cancelled'},403)
     elif u['role'] in ('staff','manager','admin'):
       transitions={'Confirmed':('Preparing',),'Preparing':('Ready',),'Ready':('Served',)}
       if order['payment_status']!='Paid' or status not in transitions.get(order['status'],()):return self.send({'error':'Order status transition is not allowed'},400)
     else:return self.send({'error':'Order access denied'},403)
     c.execute('update food_orders set status=?,updated=? where id=?',(status,datetime.datetime.now().isoformat(),order_id))
     if status=='Cancelled':c.execute("update service_tokens set status='Cancelled' where order_id=? and status='Active'",(order_id,))
     if status=='Served':c.execute("update service_tokens set status='Served',redeemed_by=? where order_id=?",(u['id'],order_id))
     c.commit();return self.send({'ok':True})
    if p.startswith('/api/queue/') and u and u['role'] in ('staff','manager','admin'):
     try:queue_id=int(p.rsplit('/',1)[1])
     except ValueError:return self.send({'error':'Queue id is invalid'},400)
     if d.get('status') not in ('Served','Cancelled'):return self.send({'error':'Queue status must be Served or Cancelled'},400)
     row=c.execute('select q.*,st.order_id,st.menu_id,st.id code from queue_entries q join service_tokens st on st.id=q.token_id where q.id=? and q.status=\'Waiting\'',(queue_id,)).fetchone()
     if not row:return self.send({'error':'Waiting queue entry not found'},404)
     c.execute('update queue_entries set status=?,served=? where id=?',(d['status'],datetime.datetime.now().isoformat(),queue_id));c.execute('update service_tokens set status=?,redeemed_by=? where id=?',(d['status'],u['id'],row['code']))
     if row['order_id'] and d['status']=='Served':c.execute("update food_orders set status='Served',updated=? where id=?",(datetime.datetime.now().isoformat(),row['order_id']))
     if row['menu_id'] and d['status']=='Served':c.execute("update tokens set token_status='Served' where id=?",(row['code'],))
     c.commit();return self.send({'ok':True})
    if p.startswith('/api/complaints/') and u and u['role'] in ('admin','manager'):
     try:request_id=int(p.rsplit('/',1)[1]);status=d.get('status');response=d.get('manager_response','')
     except (ValueError,TypeError):return self.send({'error':'Complaint id is invalid'},400)
     if status not in ('Pending','Approved','Rejected','Resolved') or not isinstance(response,str) or len(response)>2000:return self.send({'error':'Complaint status or response is invalid'},400)
     c.execute('update requests set status=? where id=? and kind=\'Complaint\'',(status,request_id))
     if c.execute('select changes()').fetchone()[0]!=1:return self.send({'error':'Complaint not found'},404)
     existing=c.execute('select priority,assigned_to from complaint_details where request_id=?',(request_id,)).fetchone();priority=d.get('priority',existing['priority'] if existing else 'Normal');assigned=d.get('assigned_to',existing['assigned_to'] if existing else None)
     if priority not in ('Low','Normal','High','Urgent'):return self.send({'error':'Complaint priority is invalid'},400)
     if assigned is not None and not c.execute("select 1 from users where id=? and role in ('staff','manager','admin')",(assigned,)).fetchone():return self.send({'error':'Assignee must be a staff or manager account'},400)
     c.execute('update complaint_details set manager_response=?,resolved_at=?,priority=?,assigned_to=? where request_id=?',(response.strip(),datetime.datetime.now().isoformat() if status=='Resolved' else None,priority,assigned,request_id));c.execute('insert into complaint_history(request_id,status,manager_response,changed_at,manager_id) values(?,?,?,?,?)',(request_id,status,response.strip(),datetime.datetime.now().isoformat(),u['id']))
     if response.strip():c.execute("insert into complaint_activity(request_id,actor_id,activity_type,body,visibility,created) values(?,?,'Manager response',?,'student',?)",(request_id,u['id'],response.strip(),datetime.datetime.now().isoformat()))
     audit(c,u['id'],'complaint',request_id,'Updated',f'{status}, {priority}');c.commit();return self.send({'ok':True})
    if p.startswith('/api/requests/') and u and u['role'] in ('admin','manager'):
     req=c.execute('select * from requests where id=?',(p.split('/')[-1],)).fetchone(); status=d.get('status')
     if not req or status not in ('Approved','Rejected'):return self.send({'error':'Request or status is invalid'},400)
     if req['kind']=='Attendance correction' and status=='Approved':
      try:
       correction=json.loads(req['message']); menu=c.execute('select id from menus where id=?',(correction['menu_id'],)).fetchone()
       if not menu:raise ValueError('Meal record no longer exists')
       if correction['action']=='add':record_attendance(c,req['user_id'],menu['id'],'correction',u['id'],correction['reason'])
       else:c.execute('delete from attendance where user_id=? and menu_id=?',(req['user_id'],menu['id']))
      except (ValueError,KeyError,sqlite3.IntegrityError) as e:c.rollback();return self.send({'error':'Could not apply attendance correction: '+str(e)},400)
     c.execute('update requests set status=? where id=?',(status,req['id'])); c.commit(); return self.send({'ok':True})
    return self.send({'error':'Not found or not allowed'},404)
 def do_DELETE(self):
    path=urlparse(self.path).path
    if path=='/api/logout':
     auth=self.headers.get('Authorization',''); tok=auth[7:] if auth.startswith('Bearer ') else ''; SESSIONS.pop(tok,None); return self.send({'ok':True})
    c=connect()
    try:
     u=self.user()
     if not u:return self.send({'error':'Please sign in'},401)
     if u['role'] not in ('admin','manager'):return self.send({'error':'Manager access is required'},403)
     if path.startswith('/api/admin/students/'):
      try:sid=int(path.rsplit('/',1)[1])
      except ValueError:return self.send({'error':'Student id is invalid'},400)
      cur=c.execute("update users set active=0 where id=? and role='student'",(sid,))
      if cur.rowcount!=1:return self.send({'error':'Student not found'},404)
      audit(c,u['id'],'student',sid,'Deactivated','Historical records retained');c.commit();return self.send({'ok':True,'active':False})
     if path.startswith('/api/admin/workers/'):
      try:wid=int(path.rsplit('/',1)[1])
      except ValueError:return self.send({'error':'Worker id is invalid'},400)
      cur=c.execute("update workers set status='Inactive' where id=?",(wid,))
      if cur.rowcount!=1:return self.send({'error':'Worker not found'},404)
      audit(c,u['id'],'worker',wid,'Deactivated');c.commit();return self.send({'ok':True,'status':'Inactive'})
     if path.startswith('/api/admin/suppliers/'):
      try:sid=int(path.rsplit('/',1)[1])
      except ValueError:return self.send({'error':'Supplier id is invalid'},400)
      cur=c.execute("update suppliers set status='Inactive' where id=?",(sid,))
      if cur.rowcount!=1:return self.send({'error':'Supplier not found'},404)
      audit(c,u['id'],'supplier',sid,'Deactivated');c.commit();return self.send({'ok':True,'status':'Inactive'})
     return self.send({'error':'Not found'},404)
    finally:c.close()
def create_admin_user():
    """Create an administrator interactively without seeding demo accounts."""
    os.environ['SMARTMESS_SEED_DEMO']='0'
    init()
    name=input('Administrator name: ').strip()
    email=input('Administrator email: ').strip().lower()
    if not name or not email or '@' not in email:
        raise SystemExit('Enter a name and a valid email address.')
    password=getpass.getpass('New password (at least 12 characters): ')
    confirm=getpass.getpass('Confirm password: ')
    if len(password)<12:
        raise SystemExit('Use a password with at least 12 characters.')
    if password!=confirm:
        raise SystemExit('The passwords did not match.')
    c=connect()
    try:
        if c.execute('select 1 from users where email=?',(email,)).fetchone():
            raise SystemExit('That email already has an account. Use a different email.')
        with c:
            c.execute("insert into users(name,email,password,role,roll,department,academic_year,hostel,room,phone,mess_status,active) values(?,?,?,'admin','','','','','','','Active',1)",(name,email,hashed(password)))
    finally:
        c.close()
    print('Administrator account created for '+email)

if __name__=='__main__':
 if len(sys.argv)>1 and sys.argv[1] in ('--migrate','--seed'):
  if sys.argv[1]=='--seed':os.environ['SMARTMESS_SEED_DEMO']='1'
  init();c=connect();version=c.execute('pragma user_version').fetchone()[0];c.close();print(f'SmartMess database is ready (schema version {version}); existing records were preserved.')
 elif len(sys.argv)>1 and sys.argv[1]=='--create-admin':
  create_admin_user()
 elif len(sys.argv)>2 and sys.argv[1]=='--backup':
  target=os.path.abspath(sys.argv[2])
  if target==os.path.abspath(DB):raise SystemExit('Backup path must be different from the live database path.')
  source=connect();destination=sqlite3.connect(target)
  try:source.backup(destination)
  finally:destination.close();source.close()
  print('Database backup created at '+target)
 elif len(sys.argv)>1:
  raise SystemExit('Usage: python app.py [--migrate|--seed|--create-admin|--backup PATH]')
 else:
  init()
  port=int(os.environ.get('PORT') or os.environ.get('SMARTMESS_PORT') or 8000)
  host=os.environ.get('SMARTMESS_HOST') or ('0.0.0.0' if os.environ.get('PORT') else '127.0.0.1')
  print(f'SmartMess running at http://{host}:{port}')
  ThreadingHTTPServer((host,port),Handler).serve_forever()
