# Container image for the NARO pipeline. The same image runs locally,
# on the NITA-U government cloud (Kubernetes) or on AWS / Azure.
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# Run the tests at build time so a broken build never becomes an image
RUN python -m unittest discover -s tests
CMD ["python", "run_pipeline.py"]
