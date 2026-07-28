FROM python:3.11-slim

WORKDIR /app

# Install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy your application code into the container
COPY . .

# Expose the port your app runs on
EXPOSE 8080

# Start the agent
CMD ["adk", "web", ".", "--host", "0.0.0.0", "--port", "8080"]
