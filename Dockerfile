FROM python:3.9-slim

# Install system dependencies
RUN apt-get update && apt-get install -y \
    wget \
    gnupg \
    xvfb \
    x11vnc \
    fluxbox \
    supervisor \
    git \
    net-tools \
    procps \
    && rm -rf /var/lib/apt/lists/*

# Install Chrome (using Playwright's recommended way or direct)
# We'll use playwright install-deps later, but let's install basic deps first
RUN pip install playwright
RUN playwright install --with-deps chromium

# Install Python dependencies
COPY requirements.txt /app/requirements.txt
WORKDIR /app
RUN pip install -r requirements.txt
RUN pip install authlib httpx

# Install noVNC
RUN git clone https://github.com/novnc/noVNC.git /opt/novnc \
    && git clone https://github.com/novnc/websockify /opt/novnc/utils/websockify \
    && ln -s /opt/novnc/vnc.html /opt/novnc/index.html

# Copy application code
COPY . /app

# Setup Supervisor
COPY supervisord.conf /etc/supervisor/conf.d/supervisord.conf

# Environment variables
ENV DISPLAY=:99
ENV RESOLUTION=1280x800x24

# Expose ports
# 8001: FastAPI
# 6080: noVNC
EXPOSE 8001 6080

# Start supervisor
CMD ["/usr/bin/supervisord", "-c", "/etc/supervisor/conf.d/supervisord.conf"]
