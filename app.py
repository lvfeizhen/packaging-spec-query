"""
包装仕样书查询系统 - Flask 主应用
"""

import os
import io
import uuid
import time
import logging
import zipfile
import tempfile
from pathlib import Path
from datetime import datetime

from flask import (
    Flask, request, jsonify, render_template, send_from_directory,
    abort, url_for, send_file
)
from werkzeug.utils import secure_filename
import openpyxl

from database import init_db, insert_record, update_record, delete_record, search_records, get_all_records, get_record_by_id, get_records_by_spec_numbers
from ocr_engine import process_image

# --- 配置 ---
BASE_DIR = Path(__file__).parent
UPLOAD_FOLDER = BASE_DIR / 'uploads'
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'bmp', 'tiff', 'tif', 'gif', 'webp', 'docx', 'docm', 'doc'}
MAX_CONTENT_LENGTH = 50 * 1024 * 1024  # 50MB

# --- 日志 ---
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s'
)
logger = logging.getLogger(__name__)

# --- Flask 应用 ---
app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'packaging-specs-system-2025')
app.config['MAX_CONTENT_LENGTH'] = MAX_CONTENT_LENGTH
app.config['UPLOAD_FOLDER'] = str(UPLOAD_FOLDER)

# 确保上传目录存在
UPLOAD_FOLDER.mkdir(parents=True, exist_ok=True)

# 启动时初始化数据库
init_db()
logger.info("数据库初始化完成")


def _normalize_records(records: list[dict]) -> list[dict]:
    """将记录中的 image_path 反斜杠转为正斜杠"""
    for r in records:
        if 'image_path' in r and r['image_path']:
            r['image_path'] = r['image_path'].replace('\\', '/')
    return records


def allowed_file(filename: str) -> bool:
    """检查文件扩展名是否允许"""
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def save_upload_file(file) -> tuple[str, str]:
    """
    保存上传文件，返回 (存储路径, 原始文件名)
    文件名格式: YYYYMMDD_HHMMSS_uuid.ext
    """
    ext = file.filename.rsplit('.', 1)[1].lower() if '.' in file.filename else 'jpg'
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    unique_id = uuid.uuid4().hex[:8]
    new_filename = f"{timestamp}_{unique_id}.{ext}"
    filepath = UPLOAD_FOLDER / new_filename
    file.save(str(filepath))
    return str(filepath), file.filename


def extract_images_from_word(file) -> list[str]:
    """
    从 Word 文档（.docx/.docm）中提取所有图片
    返回图片文件路径列表
    """
    image_paths = []
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    try:
        with zipfile.ZipFile(file) as zf:
            for name in zf.namelist():
                if 'media' in name.lower() and any(name.lower().endswith(ext) for ext in ['.png', '.jpg', '.jpeg', '.bmp', '.gif', '.webp', '.tiff', '.tif']):
                    unique_id = uuid.uuid4().hex[:6]
                    ext = name.rsplit('.', 1)[1].lower()
                    new_name = f"{timestamp}_{unique_id}_w{len(image_paths)}.{ext}"
                    filepath = UPLOAD_FOLDER / new_name
                    with zf.open(name) as src, open(str(filepath), 'wb') as dst:
                        dst.write(src.read())
                    image_paths.append(str(filepath))
                    logger.info(f"从 Word 提取图片: {name} -> {new_name}")
    except zipfile.BadZipFile:
        logger.warning("不是有效的 ZIP/Word 文件")
    return image_paths


# ============================================================
# 页面路由
# ============================================================

@app.route('/')
def index():
    """首页 - 查询页面"""
    return render_template('index.html')


@app.route('/upload')
def upload_page():
    """上传页面"""
    return render_template('upload.html')


@app.route('/admin')
def admin_page():
    """管理后台"""
    return render_template('admin.html')


# ============================================================
# API 路由
# ============================================================

@app.route('/api/upload', methods=['POST'])
def api_upload():
    """
    上传单张图片并执行 OCR 识别
    返回识别结果（不保存到数据库）
    """
    if 'file' not in request.files:
        return jsonify({'success': False, 'error': '未选择文件'}), 400

    file = request.files['file']
    if file.filename == '':
        return jsonify({'success': False, 'error': '文件名为空'}), 400

    if not allowed_file(file.filename):
        return jsonify({'success': False, 'error': f'不支持的文件格式，允许: {", ".join(ALLOWED_EXTENSIONS)}'}), 400

    try:
        ext = file.filename.rsplit('.', 1)[1].lower() if '.' in file.filename else ''
        is_word = ext in ('docx', 'docm', 'doc')

        if is_word:
            # Word 文档：提取图片后逐张 OCR
            image_paths = extract_images_from_word(file)
            if not image_paths:
                return jsonify({'success': False, 'error': 'Word 文档中未找到图片'}), 400

            all_records = []
            all_text_parts = []
            total_elapsed = 0
            first_path = image_paths[0] if image_paths else ''

            for idx, img_path in enumerate(image_paths):
                if idx > 0:
                    time.sleep(1.5)  # 避免百度 OCR QPS 限流
                t0 = time.time()
                extracted = process_image(str(img_path))
                total_elapsed += time.time() - t0
                all_records.extend(extracted.get('records', []))
                all_text_parts.append(extracted.get('all_text', ''))

            relative_path = str(Path(first_path).relative_to(BASE_DIR)).replace('\\', '/') if first_path else ''

            return jsonify({
                'success': True,
                'data': {
                    'image_path': relative_path,
                    'original_filename': file.filename,
                    'records': _normalize_records(all_records),
                    'record_count': len(all_records),
                    'all_text': '\n---\n'.join(all_text_parts),
                    'ocr_time': round(total_elapsed, 1),
                    'word_images': len(image_paths),
                }
            })
        else:
            # 普通图片
            image_path, original_filename = save_upload_file(file)
            logger.info(f"文件已保存: {image_path}")

            start_time = time.time()
            extracted = process_image(str(image_path))
            elapsed = time.time() - start_time
            logger.info(f"OCR 完成，耗时 {elapsed:.1f}s")

            relative_path = str(Path(image_path).relative_to(BASE_DIR)).replace('\\', '/')
            records = extracted.get('records', [])
            return jsonify({
                'success': True,
                'data': {
                    'image_path': relative_path,
                    'original_filename': original_filename,
                    'records': _normalize_records(records),
                    'record_count': len(records),
                    'all_text': extracted.get('all_text', ''),
                    'ocr_time': round(elapsed, 1),
                }
            })

    except Exception as e:
        logger.error(f"上传处理失败: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/batch-save', methods=['POST'])
def api_batch_save():
    """
    批量保存识别结果到数据库
    请求体: {records: [{image_path, spec_number, product_model, ...}, ...]}
    """
    data = request.get_json()
    if not data or 'records' not in data:
        return jsonify({'success': False, 'error': '缺少 records 字段'}), 400

    records = data['records']
    saved_ids = []

    try:
        for record in records:
            record_id = insert_record(record)
            saved_ids.append(record_id)

        logger.info(f"批量保存 {len(saved_ids)} 条记录")
        return jsonify({
            'success': True,
            'saved_count': len(saved_ids),
            'saved_ids': saved_ids,
        })

    except Exception as e:
        logger.error(f"批量保存失败: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/export-template')
def api_export_template():
    """下载 Excel 批量查询模版"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '批量查询模版'
    ws['A1'] = '型号'
    ws['B1'] = '客户名称'
    ws['A1'].font = openpyxl.styles.Font(bold=True)
    ws['B1'].font = openpyxl.styles.Font(bold=True)
    ws.column_dimensions['A'].width = 25
    ws.column_dimensions['B'].width = 25
    # 示例
    ws['A2'] = 'HDF2H-022002'
    ws['B2'] = '宁波奥克斯'
    ws['A3'] = 'KDF6H01'
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return send_file(
        output,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name='批量查询模版.xlsx'
    )


@app.route('/api/batch-search', methods=['POST'])
def api_batch_search():
    """
    批量查询：上传 Excel，第一列为型号或客户名
    对每行执行搜索并汇总结果
    """
    if 'file' not in request.files:
        return jsonify({'success': False, 'error': '未选择文件'}), 400

    file = request.files['file']
    if file.filename == '':
        return jsonify({'success': False, 'error': '文件名为空'}), 400

    try:
        wb = openpyxl.load_workbook(file, read_only=True)
        ws = wb.active

        # 读取 A列(型号) 和 B列(客户名称)
        queries = []
        for row in ws.iter_rows(min_row=2, max_col=2, values_only=True):
            model_val = str(row[0]).strip() if row[0] else ''
            customer_val = str(row[1]).strip() if len(row) > 1 and row[1] else ''
            if model_val or customer_val:
                queries.append((model_val, customer_val))

        if not queries:
            return jsonify({'success': False, 'error': 'Excel 中没有找到查询数据'}), 400

        results = []
        matched_count = 0
        for q_model, q_customer in queries:
            # 型号+客户都填 → AND 匹配；只填一个 → 单独搜
            result = search_records(model=q_model, customer=q_customer, page=1, per_page=200)

            seen_ids = set()
            merged = []
            for rec in result['records']:
                if rec['id'] not in seen_ids:
                    seen_ids.add(rec['id'])
                    merged.append(rec)

            # 收集仕样书编号，查出同编号的所有图片
            spec_numbers = list(set(r['spec_number'] for r in merged if r.get('spec_number')))
            if spec_numbers:
                related = get_records_by_spec_numbers(spec_numbers)
                for r in related:
                    if r['id'] not in seen_ids:
                        seen_ids.add(r['id'])
                        merged.append(r)

            found = len(merged) > 0
            if found:
                matched_count += 1

            # 按 image_path 去重（同一图片只保留一条）
            seen_images = set()
            deduped = []
            for r in merged:
                if r['image_path'] not in seen_images:
                    seen_images.add(r['image_path'])
                    deduped.append(r)

            # 构建显示关键词
            if q_model and q_customer:
                display_keyword = f'{q_model} + {q_customer}'
            else:
                display_keyword = q_model or q_customer

            results.append({
                'keyword': display_keyword,
                'found': found,
                'count': len(merged),
                'image_count': len(deduped),
                'records': _normalize_records(deduped),
            })

        return jsonify({
            'success': True,
            'total_keywords': len(queries),
            'matched_count': matched_count,
            'results': results,
        })

    except Exception as e:
        logger.error(f"批量查询失败: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/search')
def api_search():
    """
    查询仕样书
    ?model=xxx&customer=xxx&spec=xxx&page=1
    model 在型号字段中模糊匹配
    customer 在客户名称中模糊匹配
    spec 在仕样书编号中模糊匹配
    三个条件可任意组合，也可单独使用
    """
    model = request.args.get('model', '').strip()
    customer = request.args.get('customer', '').strip()
    spec = request.args.get('spec', '').strip()
    page = request.args.get('page', 1, type=int)

    if not model and not customer and not spec:
        return jsonify({'success': False, 'error': '请至少输入型号、客户名称或编号'}), 400

    try:
        result = search_records(model=model, customer=customer, spec=spec, page=page, per_page=200)
        records = result['records']

        # 收集匹配记录中的仕样书编号，查出同编号的所有图片
        spec_numbers = list(set(r['spec_number'] for r in records if r.get('spec_number')))
        if spec_numbers:
            related = get_records_by_spec_numbers(spec_numbers)
            # 合并去重（按 id）
            seen_ids = set(r['id'] for r in records)
            for r in related:
                if r['id'] not in seen_ids:
                    seen_ids.add(r['id'])
                    records.append(r)

        return jsonify({
            'success': True,
            'found': len(records) > 0,
            'total': len(records),
            'page': 1,
            'per_page': len(records),
            'records': _normalize_records(records),
        })

    except Exception as e:
        logger.error(f"查询失败: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/records')
def api_records():
    """获取所有记录列表（分页）"""
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 50, type=int)

    try:
        result = get_all_records(page=page, per_page=per_page)
        return jsonify({
            'success': True,
            'total': result['total'],
            'page': result['page'],
            'per_page': result['per_page'],
            'records': _normalize_records(result['records']),
        })
    except Exception as e:
        logger.error(f"获取记录失败: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/record/<int:record_id>', methods=['GET', 'PUT', 'DELETE'])
def api_record(record_id):
    """单条记录 CRUD"""
    if request.method == 'GET':
        record = get_record_by_id(record_id)
        if record is None:
            return jsonify({'success': False, 'error': '记录不存在'}), 404
        if record.get('image_path'):
            record['image_path'] = record['image_path'].replace('\\', '/')
        return jsonify({'success': True, 'record': record})

    elif request.method == 'PUT':
        data = request.get_json()
        if not data:
            return jsonify({'success': False, 'error': '请求体为空'}), 400
        update_record(record_id, data)
        return jsonify({'success': True, 'message': '更新成功'})

    elif request.method == 'DELETE':
        delete_record(record_id)
        return jsonify({'success': True, 'message': '删除成功'})


@app.route('/uploads/<path:filename>')
def serve_upload(filename):
    """提供上传文件的静态访问"""
    return send_from_directory(str(UPLOAD_FOLDER), filename)


# ============================================================
# 启动
# ============================================================

if __name__ == '__main__':
    app.run(debug=False, host='0.0.0.0', port=5000)
