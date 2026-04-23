FROM python:3.11-slim

# 设置工作目录
WORKDIR /app

# 复制依赖文件
COPY follower/requirements.txt ./requirements.txt

# 安装 Python 依赖
RUN pip install --no-cache-dir -r requirements.txt

# 复制应用代码
COPY . .

# 创建非 root 用户
RUN useradd -m -u 1000 appuser && chown -R appuser:appuser /app
USER appuser

# 启动命令
CMD ["python", "-m", "follower.main"]
