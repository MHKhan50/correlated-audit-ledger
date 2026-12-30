FROM python:3.12-slim
WORKDIR /app
COPY . .
ENTRYPOINT ["python", "audit_cli.py"]
CMD ["demo"]
