"""
包装仕样书查询系统 - 数据库层
SQLite 数据库初始化、表创建、CRUD 操作
"""

import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(__file__), 'packaging_specs.db')


def get_connection():
    """获取数据库连接"""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    """初始化数据库，创建表结构和索引"""
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS packaging_specs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            spec_number TEXT DEFAULT '',
            model TEXT DEFAULT '',
            customer_name TEXT DEFAULT '',
            image_path TEXT NOT NULL,
            original_filename TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # 兼容旧表结构：如果存在旧列，尝试迁移
    try:
        cursor.execute('ALTER TABLE packaging_specs ADD COLUMN model TEXT DEFAULT \'\'')
    except sqlite3.OperationalError:
        pass  # 列已存在，忽略

    # 查询索引
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_model_customer
        ON packaging_specs(model, customer_name)
    ''')
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_spec_number
        ON packaging_specs(spec_number)
    ''')

    conn.commit()
    conn.close()


def insert_record(data: dict) -> int:
    """插入一条包装仕样书记录，返回新记录 ID"""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO packaging_specs
            (spec_number, model, customer_name, image_path, original_filename)
        VALUES (?, ?, ?, ?, ?)
    ''', (
        data.get('spec_number', ''),
        data.get('model', ''),
        data.get('customer_name', ''),
        data['image_path'],
        data.get('original_filename', ''),
    ))
    conn.commit()
    record_id = cursor.lastrowid
    conn.close()
    return record_id


def update_record(record_id: int, data: dict):
    """更新一条记录"""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute('''
        UPDATE packaging_specs
        SET spec_number = ?,
            model = ?,
            customer_name = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
    ''', (
        data.get('spec_number', ''),
        data.get('model', ''),
        data.get('customer_name', ''),
        record_id,
    ))
    conn.commit()
    conn.close()


def delete_record(record_id: int):
    """删除一条记录，同时删除对应的图片文件"""
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute('SELECT image_path FROM packaging_specs WHERE id = ?', (record_id,))
    row = cursor.fetchone()
    if row:
        image_path = row['image_path']
        full_path = os.path.join(os.path.dirname(__file__), image_path)
        if os.path.exists(full_path):
            os.remove(full_path)

    cursor.execute('DELETE FROM packaging_specs WHERE id = ?', (record_id,))
    conn.commit()
    conn.close()


def search_records(model: str = '', customer: str = '', spec: str = '', page: int = 1, per_page: int = 20) -> dict:
    """
    按型号 + 客户名称 + 仕样书编号 模糊搜索
    三个条件可任意组合，也可单独使用
    model: 在 model 字段中模糊匹配
    customer: 在 customer_name 中模糊匹配
    spec: 在 spec_number 字段中模糊匹配
    """
    conn = get_connection()
    cursor = conn.cursor()

    conditions = []
    params = []

    if model:
        conditions.append('model LIKE ?')
        params.append(f'%{model}%')
    if customer:
        conditions.append('customer_name LIKE ?')
        params.append(f'%{customer}%')
    if spec:
        conditions.append('spec_number LIKE ?')
        params.append(f'%{spec}%')

    if not conditions:
        # 无条件时返回所有记录
        where_clause = '1=1'
    else:
        where_clause = ' AND '.join(conditions)

    query = f'''
        SELECT * FROM packaging_specs
        WHERE {where_clause}
        ORDER BY updated_at DESC
    '''

    # 总数
    count_query = f'''
        SELECT COUNT(*) FROM packaging_specs
        WHERE {where_clause}
    '''
    total = cursor.execute(count_query, params).fetchone()[0]

    # 分页
    offset = (page - 1) * per_page
    query += ' LIMIT ? OFFSET ?'
    params.extend([per_page, offset])

    cursor.execute(query, params)
    rows = cursor.fetchall()
    records = [dict(row) for row in rows]

    conn.close()
    return {
        'records': records,
        'total': total,
        'page': page,
        'per_page': per_page,
    }


def get_all_records(page: int = 1, per_page: int = 50) -> dict:
    """获取所有记录（分页）"""
    conn = get_connection()
    cursor = conn.cursor()

    total = cursor.execute('SELECT COUNT(*) FROM packaging_specs').fetchone()[0]
    offset = (page - 1) * per_page

    cursor.execute(
        'SELECT * FROM packaging_specs ORDER BY updated_at DESC LIMIT ? OFFSET ?',
        (per_page, offset)
    )
    rows = cursor.fetchall()
    records = [dict(row) for row in rows]
    conn.close()

    return {
        'records': records,
        'total': total,
        'page': page,
        'per_page': per_page,
    }


def get_record_by_id(record_id: int) -> dict | None:
    """根据 ID 获取单条记录"""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM packaging_specs WHERE id = ?', (record_id,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def get_records_by_spec_numbers(spec_numbers: list[str]) -> list[dict]:
    """根据多个仕样书编号获取所有关联记录"""
    if not spec_numbers:
        return []
    conn = get_connection()
    cursor = conn.cursor()
    placeholders = ','.join(['?' for _ in spec_numbers])
    cursor.execute(
        f'SELECT * FROM packaging_specs WHERE spec_number IN ({placeholders}) ORDER BY model',
        spec_numbers
    )
    rows = cursor.fetchall()
    conn.close()
    return [dict(row) for row in rows]
