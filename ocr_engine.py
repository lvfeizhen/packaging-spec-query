"""
包装仕样书查询系统 - OCR 识别模块
使用百度 OCR（通用文字识别-高精度版），支持中英文

环境变量:
    BAIDU_OCR_API_KEY    - 百度智能云 API Key
    BAIDU_OCR_SECRET_KEY - 百度智能云 Secret Key
"""

import os
import re
import base64
import logging
import time

import requests

logger = logging.getLogger(__name__)

# --- 百度 OCR API 配置 ---
AUTH_URL = 'https://aip.baidubce.com/oauth/2.0/token'
OCR_URL = 'https://aip.baidubce.com/rest/2.0/ocr/v1/accurate_basic'

# --- Token 缓存 ---
_access_token: str = ''
_token_expires_at: float = 0.0


def _get_access_token() -> str:
    """获取百度 OCR access_token（带缓存，过期自动刷新）"""
    global _access_token, _token_expires_at

    if _access_token and time.time() < _token_expires_at - 60:
        return _access_token

    api_key = os.environ.get('BAIDU_OCR_API_KEY', '')
    secret_key = os.environ.get('BAIDU_OCR_SECRET_KEY', '')
    # 环境变量未设置时从配置文件读取
    if (not api_key or not secret_key):
        try:
            import json
            config_path = os.path.join(os.path.dirname(__file__), 'config.json')
            with open(config_path, 'r', encoding='utf-8') as f:
                cfg = json.load(f)
            api_key = api_key or cfg.get('BAIDU_OCR_API_KEY', '')
            secret_key = secret_key or cfg.get('BAIDU_OCR_SECRET_KEY', '')
        except Exception:
            pass

    if not api_key or not secret_key:
        raise RuntimeError(
            '百度 OCR 密钥未配置，请设置环境变量 BAIDU_OCR_API_KEY 和 BAIDU_OCR_SECRET_KEY'
        )

    params = {
        'grant_type': 'client_credentials',
        'client_id': api_key,
        'client_secret': secret_key,
    }

    resp = requests.post(AUTH_URL, params=params, timeout=30)
    result = resp.json()

    if 'access_token' not in result:
        error_msg = result.get('error_description', result.get('error', '未知错误'))
        raise RuntimeError(f'获取百度 OCR access_token 失败: {error_msg}')

    _access_token = result['access_token']
    _token_expires_at = time.time() + result.get('expires_in', 2592000)
    logger.info('百度 OCR access_token 获取成功')
    return _access_token


def _image_to_base64(image_path: str) -> str:
    """将图片文件转为 base64 编码字符串"""
    with open(image_path, 'rb') as f:
        return base64.b64encode(f.read()).decode('utf-8')


def recognize_image(image_path: str) -> list[str]:
    """对图片执行 OCR，返回识别到的所有文字行列表"""
    token = _get_access_token()
    image_b64 = _image_to_base64(image_path)

    url = f'{OCR_URL}?access_token={token}'
    payload = {
        'image': image_b64,
        'language_type': 'CHN_ENG',
        'detect_direction': 'true',
        'paragraph': 'false',
        'probability': 'true',
    }

    start = time.time()
    resp = requests.post(url, data=payload, timeout=30)
    elapsed = time.time() - start

    result = resp.json()

    if 'error_code' in result:
        error_msg = result.get('error_msg', '未知错误')
        logger.error(f'百度 OCR 识别失败: [{result["error_code"]}] {error_msg}')
        raise RuntimeError(f'百度 OCR 识别失败: {error_msg}')

    words_result = result.get('words_result', [])
    texts = []
    for item in words_result:
        text = item.get('words', '').strip()
        confidence = item.get('probability', {}).get('average', 0)
        if text and confidence > 0.3:
            texts.append(text)

    logger.info(
        f'百度 OCR 识别到 {len(texts)} 行文字 (耗时 {elapsed:.2f}s): {texts[:20]}'
    )
    return texts


# ── 模型编码匹配 ─────────────────────────────────────────────

# 不是编码的英文单词黑名单
_STOP_WORDS = {
    'product', 'material', 'quantity', 'supplier', 'name', 'part', 'no', 'number',
    'date', 'size', 'weight', 'model', 'type', 'code', 'spec', 'rev', 'lot',
    'description', 'unit', 'total', 'box', 'label', 'component', 'seal', 'seat',
    'valve', 'body', 'note', 'length', 'width', 'height', 'volume', 'area',
    'version', 'page', 'index', 'item', 'sign', 'check', 'approve', 'draw',
    'design', 'standard', 'reference', 'remark', 'tag', 'application',
    'rosholod', 'imp', 'ex',
}

# 不是客户名的行黑名单（表格结构相关的词）
_NON_CUSTOMER_WORDS = {
    '共页', '序号', '客户名称', '阀体型号', '内包装说明', '备注',
    '包装仕样书', '查询系统', '注', '说明', '文件编号', '签字', '日期',
    '标记', '处数', '更改文件号', '设计', '校对', '审核', '批准', '审定',
    '工艺', '标准化', '阶段标记', '重量', '比例', '图样标记',
    'HDF', 'KDF', '小阀', '系列', '阀体', '客户', '清单',
    '型', '内', '外', '标准', '执行',
}


def _is_model_code(text: str) -> bool:
    """判断一行文字是否像阀体型号编码

    硬规则：型号绝不含中文，必须同时有字母和数字。
    明确排除：尺寸（mm/cm/m/kg/g/L）、倍数（×/x）、日期等。
    """
    text = text.strip()
    if len(text) < 3:
        return False
    # 含中文 → 绝不可能是型号
    if re.search(r'[一-鿿]', text):
        return False
    # 纯数字 → 不是型号
    if re.match(r'^\d+$', text):
        return False
    # 尺寸/重量单位 → 不是型号 (如 470×310×217mm, 10.8kg, 340×168×190)
    if re.search(r'(mm|cm|kg|g|L|ml|oz|inch|in)\s*$', text, re.IGNORECASE):
        return False
    # 含有 × 的数字模式 → 尺寸 (如 470×310×217)
    if re.search(r'\d+\s*[×xX]\s*\d+', text):
        return False
    # 以 x 开头的数字模式 → 尺寸片段 (如 x325x2)
    if re.match(r'^[xX×]\d+', text):
        return False
    # 订货号/订货代码 (SoV..., PN...) → 不是阀体型号
    if re.match(r'^(SoV|SOV|PN|pn)\d', text):
        return False
    # LOT号、批号 (如 M51025255mLOTNO)
    if re.search(r'LOT', text, re.IGNORECASE):
        return False
    # NAM/NAM2 等标签 → 不是型号
    if re.match(r'^NAM\d*$', text, re.IGNORECASE):
        return False
    # BS开头 + 数字 → 仕样书编号碎片，不是型号
    if re.match(r'^BS\d+', text, re.IGNORECASE):
        return False
    # 冷媒/油品编号 (如 R134a, ICI-32H)
    if re.match(r'^(R\d{2,3}|ICI-\d)', text, re.IGNORECASE):
        return False
    # 电压/电气规格 (如 AC24V50Hz/60Hz)
    if re.match(r'^(AC|DC)\d+', text, re.IGNORECASE):
        return False
    # NO. / N0. 编号标记 (如 NO.5, U9NO, 1NO) → 不是型号
    if re.search(r'(^NO[.\d]|\dNO$|\dNO\d)', text, re.IGNORECASE):
        return False
    # 日期格式 (如 2025.10.21)
    if re.match(r'^\d{2,4}[./-]\d{1,2}[./-]\d{1,2}$', text):
        return False
    # 文件/图号 (如 SG-33-370-300F, F1, F2)
    if re.match(r'^(SG|F\d)\b', text, re.IGNORECASE):
        return False
    # 纸箱/包装编号 (如 BZ-YSF32L01-05, BG-xxx) — 不是阀体型号
    if re.match(r'^(BZ|BG|B)\s*[-_]\s*[A-Za-z0-9]', text, re.IGNORECASE):
        return False
    # 常见英文非编码词
    if text.lower() in _STOP_WORDS:
        return False
    # 必须同时包含数字和字母
    if not re.search(r'[0-9]', text):
        return False
    if not re.search(r'[A-Za-z]', text):
        return False
    return True


def _is_s_code(text: str) -> bool:
    """判断是否包含 S- 开头的仕样书编号（可能在标签后面如 '编号：S-33BS1480'）

    S- 后面整体必须包含至少一个字母，纯数字不是仕样书编号（如 5-722）。
    例如 S-33BS1480、S-22BS151 是仕样书编号，15-722 不是。
    """
    m = re.search(r'[S5]\s*-\s*[A-Za-z0-9\-_/.]+', text.strip(), re.IGNORECASE)
    if not m:
        return False
    # 提取出的部分必须包含至少一个字母
    code = m.group()
    return bool(re.search(r'[A-Za-z]', code))


def _extract_s_code(text: str) -> str:
    """从文本中提取 S- 仕样书编号，返回纯净编号（如 'S-33BS1480'）

    纯数字序列（如 15-722）不是仕样书编号。
    """
    m = re.search(r'[S5]\s*-\s*[A-Za-z0-9\-_/.]+', text, re.IGNORECASE)
    if not m:
        return ''
    code = re.sub(r'\s+', '', m.group())
    # 必须包含至少一个字母，否则不是仕样书编号
    if not re.search(r'[A-Za-z]', code):
        return ''
    return code


def _is_number_marker(text: str) -> bool:
    """判断是否是表格行号标记（纯数字 1-99）"""
    text = text.strip()
    if re.match(r'^\d{1,2}$', text):
        n = int(text)
        return 1 <= n <= 99
    return False


def _is_header_line(text: str) -> bool:
    """判断是否是非客户名的表头/结构行"""
    text = text.strip()
    if re.search(r'[一-鿿]', text):
        for w in _NON_CUSTOMER_WORDS:
            if w in text:
                return True
        # 很短的中文且不含公司关键词，可能是表头
        if len(text) <= 3:
            return True
    return False


def _looks_like_customer(text: str) -> bool:
    """判断一行文字是否像客户名称（含中文公司名或英文公司名）

    硬规则：客户名称绝不包含数字。宁缺毋滥。
    """
    text = text.strip()
    if not text:
        return False

    # ── 硬规则：客户名称不含数字 ──
    if re.search(r'\d', text):
        return False

    # ── 排除纯括号内容 ──
    if re.match(r'^\(.*\)$', text):
        return False

    # ── 排除描述性/表格结构文本 ──
    desc_keywords = ['执行', '标准', '仕样书', '专用袋', '专用章', '说明', '要求',
                     '图样', '标记', '处数', '更改', '文件', '阶段', '比例',
                     '重量', '设计', '校对', '审核', '批准', '审定', '工艺',
                     '标准化', '签字', '日期', '备注', '注：', '注:', '共页',
                     '阀体型号', '内包装', '客户名称', '顾客名称', '客户清单', '序号',
                     '型号对照表', '每箱数量', '产品名称', '包装尺寸',
                     '大包装', '规格', '材质', '数量', '单重',
                     '第', '页', '三花专用袋', '三花公司',
                     '自下发之日起', '下发', '之日起', '起执行',
                     '零售市场', '单品重', '毛重', '净重', '生产国',
                     '接管描述', '电气特性', 'UPC代码', '订货代码', '标贴', 'ROHS',
                     '进行调整', '调整', '可根据', '相对位置', '边距',
                     '对应产品', '技术用章', '技术专用章', '对应', '用章',
                     # 占位符/标签文本（非客户名）
                     '详见正文', '识别正文', '详见', '见正文',
                     '物料名称', '供方包装专用', '包装专用',
                     '中国制造', 'Made in China', 'Made In China', 'MADE IN CHINA',
                     '适用介质', 'HFC', 'HCFC', '包装单位', '单品重', '每箱',
                     '包装箱', '外箱', '纸箱', '纸盒', '单位',
                     # 三花自家信息不是客户
                     '浙江三花', '三花智能控制', '三花股份', '制冷产品', '制冷配件',
                     '智能控制', '股份有限公司',
                     # 公司地址/联系方式
                     '地址', '电话', '传真', '邮编', '收货单位', '发货单位',
                     '产品名称', '产品型号', '数量', '批号', '体积', '重量',
                     '电磁阀', '接管', 'ODF', '焊接',
                     '易碎物品', '易碎', '小心轻放', '向上', '防潮', '怕晒',
                     '顾客零件号', '顾客号', '零件号', '图号', '纸箱型号',
                     '技术专用章', '质检专用章', '受控', '密件',
                     '组件', '芯铁', '铁芯', '阀芯', '阀体', '线圈',
                     'Product name', 'Core iron', 'component', 'SanHua P/N',
                     'Quantity', '每箱数量', '产品名称',
                     # 设备/产品类（不带公司后缀的通常是产品名不是客户）
                     '制冷设备', '暖通设备', '空调设备', '电器设备',
                     '单向阀', '活塞', '过滤器', '电磁阀', '膨胀阀',
                     '四通阀', '截止阀', '球阀', '换向阀', '节流阀',
                     '常闭式', '常开式', '液管路', '气管路', '元件']
    for kw in desc_keywords:
        if kw in text:
            return False

    # ── 含中文：进一步过滤 ──
    if re.search(r'[一-鿿]', text):
        if _is_header_line(text):
            return False
        # 太短的中文（≤2字）通常不是完整客户名，宁缺毋滥
        if len(text) <= 2:
            return False
        # 含阀/泵/管/器/件/机 等产品词但不是公司名 → 不是客户
        # 公司名通常含 公司/集团/有限/科技/实业/厂/贸易 等
        company_markers = ['公司', '集团', '有限', '科技', '实业', '厂', '贸易',
                           'Co.', 'Ltd', 'Inc', 'Corp', 'LLC', 'GmbH']
        product_markers = ['阀', '泵', '器', '组件', '元件', '零件', '配件',
                           '单向', '双向', '三通', '四通', '止回', '截止',
                           '电磁', '电动', '气动', '手动', '液压',
                           '介质', '压力', '功率', '电压', '电流', '频率',
                           '工作压', '最大工', '适用', '冷媒', '冷冻', '温度']
        has_company = any(m in text for m in company_markers)
        has_product = any(m in text for m in product_markers)
        # 有产品特征但没有公司特征 → 不是客户
        if has_product and not has_company:
            return False
        return True

    # ── 纯英文但含公司标识 ──
    for kw in ['Co.', 'Ltd', 'Inc', 'Corp', 'LLC', 'GmbH', 'S.A.', 'B.V.']:
        if kw.lower() in text.lower():
            return True
    return False


def _extract_header_field(text_lines: list[str], field_names: list[str], max_distance: int = 3) -> str:
    """
    从文档头部提取字段值，如从"顾客名称：顿汉布什"中提取"顿汉布什"。

    field_names: 可能的字段标签列表，如 ['顾客名称', '客户名称']
    max_distance: 标签后最多查找多少行
    返回字段值文本或空字符串
    """
    for i, line in enumerate(text_lines):
        line_stripped = line.strip()
        for field in field_names:
            if field in line_stripped:
                # 同行冒号后面
                after_label = line_stripped.split(field, 1)[-1].strip().lstrip(':：').strip()
                if after_label and not after_label.startswith('：') and len(after_label) >= 2:
                    return after_label
                # 查找后续非空非表头行
                for j in range(i + 1, min(i + 1 + max_distance, len(text_lines))):
                    next_line = text_lines[j].strip()
                    if not next_line:
                        continue
                    if _is_header_line(next_line):
                        continue
                    if re.match(r'^\d{2,4}[./-]\d{1,2}[./-]\d{1,2}$', next_line):
                        continue  # 日期
                    if re.match(r'^\d+$', next_line):
                        continue  # 纯数字
                    if next_line in ('详见正文', '识别正文', '详见', '见正文'):
                        continue
                    if len(next_line) >= 2:
                        return next_line
                break
    return ''


def _parse_model_comparison_table(text_lines: list[str], main_spec: str) -> list[dict]:
    """
    解析"产品型号与客户的型号对照表"（三花型号对照表）。

    表格结构（OCR 按行返回）：
        三花型号
        客户
        客户型号
        备注
        HDF6H82K      ← 三花型号
        顿汉布什        ← 客户
        A200140       ← 客户型号
        注意阀体需套... ← 备注
        HDF15H81K     ← 下一行三花型号
        ...

    返回: [{'spec_number': ..., 'model': 'HDF6H82K', 'customer_name': '顿汉布什'}, ...]
    """
    # 找到"三花型号"表头（支持中英文变体）
    header_idx = -1
    for i, line in enumerate(text_lines):
        if '三花型号' in line or re.match(r'^SanHua\s+P/?N', line, re.IGNORECASE):
            header_idx = i
            break

    if header_idx < 0:
        return []

    # 确定表头占了几行（从"三花型号"开始，直到第一个 model code 出现）
    # 表头通常是: 三花型号, 客户, 客户型号, 备注 (4列 = 最多4行OCR文字)
    data_start = -1
    for i in range(header_idx + 1, min(header_idx + 8, len(text_lines))):
        line = text_lines[i].strip()
        if _is_model_code(line):
            data_start = i
            break

    if data_start < 0:
        return []

    # 表头行数 = data_start - header_idx（通常是 4）
    group_size = data_start - header_idx
    # group_size 应该在 2-6 之间合理
    if group_size < 2 or group_size > 6:
        # 退化为柔性模式：按 model code 分组
        group_size = None

    records = []
    i = data_start
    while i < len(text_lines):
        model_line = text_lines[i].strip()
        clean_model = re.sub(r'\s+', '', model_line)

        # 确认是模型编码
        if not _is_model_code(clean_model):
            i += 1
            continue

        # 排除客户型号列的数据（纯数字+字母但可能误判）
        # 三花型号通常以 HDF/KDF/YSF/MQ 等开头
        # 客户型号可能以 A/P/等开头

        # 提取客户名称：在模型行之后的几行中查找
        customer = ''
        if group_size:
            look_range = list(range(i + 1, min(i + group_size, len(text_lines))))
        else:
            look_range = list(range(i + 1, min(i + 5, len(text_lines))))

        for j in look_range:
            candidate = text_lines[j].strip()
            if not candidate:
                continue
            # 如果遇到下一个 model code，停止查找
            if _is_model_code(candidate):
                break
            if _looks_like_customer(candidate):
                customer = candidate
                break

        records.append({
            'spec_number': main_spec,
            'model': clean_model,
            'customer_name': customer,
        })

        # 跳到下一个 model code（跳过当前组的其余行）
        if group_size:
            next_i = i + group_size
        else:
            next_i = i + 1

        # 但需要验证 next_i 处是否真的是 model code
        # 如果不是，向前搜索
        found_next = False
        for j in range(next_i, min(next_i + 6, len(text_lines))):
            if _is_model_code(text_lines[j].strip()):
                i = j
                found_next = True
                break

        if not found_next:
            break

    # 过滤：只保留看起来像三花型号的（排除明显的客户型号和零件号）
    # 三花型号特征：通常是 HDF, KDF, YSF, MQ, SDF 等前缀
    filtered = []
    for r in records:
        m = r['model']
        # 排除明显是客户型号的（A + 纯数字，P + 纯数字，单字母+数字较短）
        # A200140, A200137 → 客户型号
        if re.match(r'^[A-PR-Z]\d{4,}$', m) and not re.match(r'^(HDF|KDF|YSF|MQ|SDF|XDF)', m, re.IGNORECASE):
            continue
        # 排除纯零件号（MDF- 开头 + 数量后缀）
        if re.match(r'^MDF-', m, re.IGNORECASE):
            continue
        # 排除文档编号（罗马数字前缀如 II-, 1I-, III-）
        if re.match(r'^[IVX1-9]+[I]-', m):
            continue
        # 排除文档引用编号（含 -MU- 段或 R+数字 修订标记，如 HDF-MU-R2203）
        if re.search(r'-MU-', m, re.IGNORECASE):
            continue
        if re.search(r'-R\d{3,}$', m, re.IGNORECASE):
            continue
        filtered.append(r)

    if filtered:
        logger.info(f"三花型号对照表解析完成: {len(filtered)} 条记录（原始 {len(records)} 条）")
        for r in filtered:
            logger.info(f"  → [{r['spec_number']}] model={r['model']} customer={r['customer_name']}")

    return filtered


def extract_table_rows(text_lines: list[str]) -> list[dict]:
    """
    解析表格型包装仕样书，按行提取 客户+阀体型号 配对。

    表格结构:
        [页眉区] S-33BS464 ...
        [标题行] ...客户清单
        [表头] 序号 客户名称 阀体型号 ...
        [数据行] 1  客户A  MODEL1
        [数据行] 2  客户B  MODEL2  MODEL3
        ...

    返回: [{'spec_number': 'S-33BS464', 'model': 'KDF6H01', 'customer_name': '宁波奥克斯'}, ...]
    """
    n = len(text_lines)

    # ── 第一步：收集所有 S- 仕样书编号 ──
    all_s_codes = []
    for line in text_lines:
        line = line.strip()
        if _is_s_code(line):
            code = _extract_s_code(line)
            if code:
                all_s_codes.append(code)

    # 主编号 = 第一个（通常在右上角）
    main_spec = all_s_codes[0] if all_s_codes else ''

    # ── 第二步：从文档头部提取客户名称（"顾客名称：顿汉布什"）──
    header_customer = _extract_header_field(text_lines, ['顾客名称', '客户名称'])

    # ── 第三步：找到所有数字行号标记 ──
    number_indices = []
    for i, line in enumerate(text_lines):
        if _is_number_marker(line):
            number_indices.append(i)

    logger.info(f"检测到 {len(number_indices)} 个表格行号标记: indices={number_indices[:10]}...")

    # ── 第四步：优先使用行号表格解析（如果有 ≥3 行号标记）──
    if len(number_indices) >= 3:
        records = _parse_table_mode(text_lines, number_indices, main_spec)
        # 用头部提取的客户名称补齐
        if header_customer:
            for r in records:
                if not r['customer_name']:
                    r['customer_name'] = header_customer
        return records

    # ── 第五步：尝试解析"三花型号对照表"（无行号的表格型文档）──
    model_table_records = _parse_model_comparison_table(text_lines, main_spec)
    if model_table_records:
        for r in model_table_records:
            if not r['customer_name'] and header_customer:
                r['customer_name'] = header_customer
        return model_table_records

    # ── 第六步：非表格文档，用旧逻辑 ──
    single = _extract_single_entry(text_lines)
    single['spec_number'] = main_spec or single['spec_number']

    # 优先使用头部提取的客户名称
    if header_customer and (not single['customer_name'] or single['customer_name'] in ('详见正文', '识别正文')):
        single['customer_name'] = header_customer

    # 单条模式下如有多个型号，展开为多条记录
    models = single.pop('_models', [])
    # 过滤掉明显非三花型号的代码
    filtered_models = _filter_model_codes(models)
    if filtered_models:
        models = filtered_models
    if len(models) > 1:
        records = []
        for m in models:
            records.append({
                'spec_number': single['spec_number'],
                'model': m,
                'customer_name': single['customer_name'],
            })
        return records
    return [single]


def _parse_table_mode(text_lines: list[str], number_indices: list[int], main_spec: str) -> list[dict]:
    """按表格模式解析：每个行号标记对应一行数据"""
    records = []

    for idx_pos, ni in enumerate(number_indices):
        next_ni = number_indices[idx_pos + 1] if idx_pos + 1 < len(number_indices) else len(text_lines)
        segment = text_lines[ni + 1 : next_ni]

        customer = ''
        models = []
        found_customer_before_models = False

        for line in segment:
            line = line.strip()
            if not line:
                continue

            # S- 编号（备注列里的）
            if _is_s_code(line):
                continue

            # 模型编码
            if _is_model_code(line):
                clean = re.sub(r'\s+', '', line)
                if re.match(r'^(SG|F\d|[A-Z]\d?$)', clean, re.IGNORECASE):
                    continue
                models.append(clean)
                # 如果之前已有客户，标记之（后面的中文通常是包装说明而非客户）
                if customer:
                    found_customer_before_models = True
                continue

            # 客户名称 — 只在还没找到真正客户时取
            if _looks_like_customer(line) and not found_customer_before_models:
                if not customer or len(line) > len(customer):
                    customer = line

        # 有型号就生成记录（客户名为空也保留型号）
        if models:
            for model in models:
                records.append({
                    'spec_number': main_spec,
                    'model': model,
                    'customer_name': customer,
                })
        elif customer:
            records.append({
                'spec_number': main_spec,
                'model': '',
                'customer_name': customer,
            })

    if not records:
        logger.warning("表格解析未产生记录，退回单条模式")
        single = _extract_single_entry(text_lines)
        single['spec_number'] = main_spec or single['spec_number']
        return [single]

    logger.info(f"表格解析完成: {len(records)} 条记录")
    for r in records[:5]:
        logger.info(f"  → [{r['spec_number']}] {r['model']} @ {r['customer_name']}")
    return records


def _filter_model_codes(codes: list[str]) -> list[str]:
    """
    过滤模型编码列表，排除：
    - 客户型号（单字母+4位以上数字，如 A200140、P12345）
    - O-ring / 零件号（MDF- 开头）
    - 文档编号（罗马数字前缀）
    - 纸箱型号（BZ-/BG- 开头，已在 _is_model_code 中排除）
    - 含中文括号数量标注的（如 MDF-A03-048001(48只)）
    """
    filtered = []
    for code in codes:
        # 清理括号内容
        clean = re.sub(r'\(.*$', '', code).strip()
        if not clean:
            continue

        # 排除客户型号：单个大写字母 + 4位以上纯数字（A200140, P12345）
        if re.match(r'^[A-PR-Z]\d{4,}$', clean) and not re.match(r'^(HDF|KDF|YSF|MQ|SDF|XDF)', clean, re.IGNORECASE):
            continue

        # 排除零件号（MDF- 前缀）
        if re.match(r'^MDF-', clean, re.IGNORECASE):
            continue

        # 排除文档编号（罗马数字前缀如 II-, 1I-, III-）
        if re.match(r'^[IVX\d]+[I]-', clean):
            continue
        # 排除文档引用编号（含 -MU- 段或 R+数字 修订标记，如 HDF-MU-R2203）
        if re.search(r'-MU-', clean, re.IGNORECASE):
            continue
        if re.search(r'-R\d{3,}$', clean, re.IGNORECASE):
            continue

        # 再次通过 _is_model_code 确认
        if not _is_model_code(clean):
            continue

        filtered.append(clean)

    return filtered


def _extract_single_entry(text_lines: list[str]) -> dict:
    """非表格文档的单条提取逻辑（兼容旧版）"""
    result = {
        'spec_number': '',
        'model': '',
        'customer_name': '',
    }

    # ── 提取所有编码 ──
    all_codes = []
    for line in text_lines:
        line = line.strip()
        if not line:
            continue
        pattern1 = re.findall(r'[A-Za-z][A-Za-z0-9][A-Za-z0-9\-_/.()]*[A-Za-z0-9]', line)
        pattern2 = re.findall(r'[S5]\s*-\s*[A-Za-z0-9][A-Za-z0-9\-_/.()]*', line)
        for code in pattern1 + pattern2:
            code = code.strip('-_/. ')
            if len(code) < 3:
                continue
            if re.match(r'^\d+$', code):
                continue
            if re.search(r'[一-鿿]', code):
                continue
            if code.lower() in _STOP_WORDS:
                continue
            if not re.search(r'[0-9]', code):
                continue
            # 排除纸箱/包装编号 (BZ-xxx, BG-xxx)
            if re.match(r'^(BZ|BG)\s*[-_]', code, re.IGNORECASE):
                continue
            # 排除 S-pattern 但无字母（如 5-722）— 不是仕样书编号也不是型号
            if re.match(r'^[S5]\s*-\s*', code, re.IGNORECASE) and not re.search(r'[A-Za-z]', code):
                continue
            # 使用 _is_model_code 做最终校验（过滤尺寸、SG-、日期等）
            if not _is_model_code(code) and not re.match(r'^S\s*-\s*', code, re.IGNORECASE):
                continue
            all_codes.append(code)

    def normalize(s):
        return re.sub(r'[\s\-_/.]', '', s).upper()

    # 先去重（完全相同的只保留一个）
    seen = set()
    unique_by_value = []
    for code in all_codes:
        key = normalize(code)
        if key not in seen:
            seen.add(key)
            unique_by_value.append(code)
    all_codes = unique_by_value

    sorted_by_len = sorted(enumerate(all_codes), key=lambda x: len(x[1]), reverse=True)
    keep = set()
    for idx, c in sorted_by_len:
        c_norm = normalize(c)
        # 只移除明显是碎片的短子串（<6字符），保留有效型号
        if len(c_norm) < 6 and any(c_norm != normalize(all_codes[i]) and c_norm in normalize(all_codes[i]) for i in keep):
            continue
        keep.add(idx)
    unique_codes = [all_codes[i] for i in sorted(keep)]

    s_codes = []
    model_codes = []
    for code in unique_codes:
        clean = re.sub(r'\s+', '', code)
        if re.match(r'^S\s*-\s*', clean, re.IGNORECASE):
            s_codes.append(clean)
        else:
            model_codes.append(clean)

    if s_codes:
        result['spec_number'] = s_codes[0]
    if model_codes:
        result['model'] = model_codes[0]
        result['_models'] = model_codes  # 保留所有型号供展开

    # ── 提取客户名称（统一使用 _looks_like_customer）──
    for i, line in enumerate(text_lines):
        stripped = line.strip()
        if _looks_like_customer(stripped):
            customer = stripped
            # 检查后续行是否以 "/" 开头（续行客户名，最多往前看5行）
            for j in range(i + 1, min(i + 6, len(text_lines))):
                next_line = text_lines[j].strip()
                if next_line.startswith('/'):
                    customer += next_line
                else:
                    break
            result['customer_name'] = customer
            break

    for key in ['spec_number', 'model', 'customer_name']:
        result[key] = result[key].strip().rstrip(':：.-_ ').strip()

    return result


def process_image(image_path: str) -> dict:
    """
    处理一张图片：OCR 识别 + 字段提取（支持表格型文档）

    返回:
        {
            'all_text': '...',
            'records': [
                {'spec_number': 'S-33BS464', 'model': 'KDF6H01', 'customer_name': '宁波奥克斯'},
                ...
            ]
        }
    """
    text_lines = recognize_image(image_path)
    records = extract_table_rows(text_lines)
    full_text = '\n'.join(text_lines)

    return {
        'all_text': full_text,
        'records': records,
    }
