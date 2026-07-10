"""
包装仕样书查询系统 - 生产环境启动入口
使用 waitress WSGI 服务器，比 Flask dev server 更稳定
"""
import os
import sys
from waitress import serve
from app import app

if __name__ == '__main__':
    # 确保 uploads 目录存在
    os.makedirs('uploads', exist_ok=True)

    port = int(os.environ.get('PORT', 5000))
    print(f' 包装仕样书查询系统 启动中...')
    print(f' 访问地址: http://0.0.0.0:{port}')
    print(f' 按 Ctrl+C 停止服务')

    serve(app, host='0.0.0.0', port=port, threads=8)
