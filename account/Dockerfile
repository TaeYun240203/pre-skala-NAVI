FROM python:3.12-slim
WORKDIR /opt/account
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt && useradd -u 10001 -m backend && install -d -o backend data
COPY service ./service
USER 10001
EXPOSE 8000
CMD ["uvicorn", "service.main:app", "--host", "0.0.0.0", "--port", "8000"]
