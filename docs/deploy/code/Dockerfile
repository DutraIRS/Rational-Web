FROM python:3.13-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV RATIONAL_ENV=production
USER nobody
CMD ["python", "app.py", "--prod"]
