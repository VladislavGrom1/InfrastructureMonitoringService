FROM python:3.9-alpine
RUN apk add --no-cache tcpdump
RUN pip install docker
WORKDIR /app
COPY agent.py .
CMD ["python", "-u", "agent.py"]