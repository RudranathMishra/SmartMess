"""Persistent meal schedules and reuse of previously published menus."""
import datetime
import sqlite3


MEALS = ('Breakfast', 'Lunch', 'Snacks', 'Dinner')


def ensure_schema(c):
    if 'archived' not in {r['name'] for r in c.execute('pragma table_info(menus)')}:
        c.execute('alter table menus add column archived integer not null default 0')


def details(data):
    try:
        day = datetime.date.fromisoformat(data['date'])
        deadline = datetime.datetime.fromisoformat(data['deadline'])
        capacity = int(data['capacity'])
        meal, items = data['meal'], data['items'].strip()
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ValueError('Enter a date, meal, items, capacity and deadline.') from None
    if deadline.tzinfo is not None:
        deadline = deadline.astimezone().replace(tzinfo=None)
    if meal not in MEALS or not items or len(items) > 1000 or not 1 <= capacity <= 10000:
        raise ValueError('Choose a valid meal, menu and capacity.')
    if day < datetime.date.today() or deadline.date() > day or deadline < datetime.datetime.now():
        raise ValueError('Choose a current or future date and a future booking deadline on or before that date.')
    return day.isoformat(), meal, items, capacity, deadline.isoformat(timespec='seconds')


def create(c, data):
    values = details(data)
    return c.execute('insert into menus(date,meal,items,capacity,deadline) values(?,?,?,?,?)', values).lastrowid


def copy_day(c, source, target):
    try:
        source_day = datetime.date.fromisoformat(source)
        target_day = datetime.date.fromisoformat(target)
    except (TypeError, ValueError):
        raise ValueError('Choose valid source and destination dates.') from None
    if target_day < datetime.date.today() or source_day == target_day:
        raise ValueError('Choose a different destination date of today or later.')
    rows = c.execute('select * from menus where date=? and archived=0 order by id', (source,)).fetchall()
    if not rows:
        raise ValueError('No published meals found on the source date.')
    deadline = datetime.datetime.combine(target_day, datetime.time(23, 59))
    if target_day > datetime.date.today():
        deadline = datetime.datetime.combine(target_day - datetime.timedelta(days=1), datetime.time(20))
        if deadline <= datetime.datetime.now():
            deadline = min(datetime.datetime.now() + datetime.timedelta(hours=1),
                           datetime.datetime.combine(target_day, datetime.time(23, 59)))
    if deadline <= datetime.datetime.now():
        raise ValueError('The destination booking deadline has passed.')
    count = 0
    for row in rows:
        if c.execute('select 1 from menus where date=? and meal=?', (target, row['meal'])).fetchone():
            continue
        menu_id = c.execute('insert into menus(date,meal,items,capacity,deadline) values(?,?,?,?,?)',
                            (target, row['meal'], row['items'], row['capacity'], deadline.isoformat())).lastrowid
        c.execute('''insert into food_items(menu_id,name,price,available,ingredients,dietary,jain,allergens,vendor_id,category)
                     select ?,name,price,available,ingredients,dietary,jain,allergens,vendor_id,category
                     from food_items where menu_id=? and category='Menu' ''', (menu_id, row['id']))
        count += 1
    return count


if __name__ == '__main__':
    from pathlib import Path
    c = sqlite3.connect(Path(__file__).with_name('smartmess.db'))
    c.row_factory = sqlite3.Row
    try:
        with c:
            ensure_schema(c)
            today = datetime.date.today()
            if not c.execute('select 1 from menus where date>=? and archived=0', (today.isoformat(),)).fetchone():
                source = c.execute('select max(date) from menus where date<? and archived=0', (today.isoformat(),)).fetchone()[0]
                if source:
                    for day in (today, today + datetime.timedelta(days=1)):
                        print(day, 'meals restored', copy_day(c, source, day.isoformat()))
            else:
                print('Current published menus already exist; no meals added.')
    finally:
        c.close()
