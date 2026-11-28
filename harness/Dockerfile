FROM python:3.12-slim
WORKDIR /opt/harness
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt && useradd -u 10001 -m harness
COPY src ./src
USER 10001
EXPOSE 8000
CMD ["uvicorn", "harness.app:app", "--app-dir", "src", "--host", "0.0.0.0", "--port", "8000"]
