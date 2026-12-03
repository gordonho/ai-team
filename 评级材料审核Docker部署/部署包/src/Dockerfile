FROM python:3.12-slim

# PyMuPDF / Pillow 为 manylinux wheel，无需额外系统库；
# Windows 系统 OCR 在 Linux 不可用，截图页会自动降级为只用文字层。
WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY core ./core
COPY rules ./rules
COPY static ./static
COPY tools ./tools
COPY samples ./samples
COPY docs ./docs
COPY app.py cli.py ./

ENV HOST=0.0.0.0 PORT=8765
EXPOSE 8765

# 材料与报告写在 /app/data，建议挂载卷持久化
VOLUME ["/app/data"]

CMD ["python", "app.py"]
