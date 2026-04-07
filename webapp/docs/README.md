# ZPL App - P&L Management System

This is a Python Flask application to manage employee P&L data.
It uses PostgreSQL with TimescaleDB-enabled storage for application and market time-series data.

## Features
- **Master User**: Add and delete employees.
- **Editor User**: Enter date-wise P&L amounts and notes for employees.
- **Summary**: Filter and view P&L records by date range, and see the total P&L.
  - No default credentials are provisioned in secure mode.

## How to Run on Windows
1. Make sure you have **Python 3** installed and added to your system PATH.
2. Open a terminal (Command Prompt or PowerShell) in this folder (`ZPL App`).
3. Create a virtual environment:
   ```cmd
   python -m venv venv
   ```
4. Activate the virtual environment:
   ```cmd
   venv\Scripts\activate
   ```
5. Ensure PostgreSQL is reachable and `ZPL_PG_DSN` points to the app database.
6. Install the required dependencies:
   ```cmd
   pip install -r requirements.txt
   ```
7. Run the application:
   ```cmd
   python app.py
   ```
8. Open your web browser and navigate to `http://localhost:5000`.

## How to Deploy on Ubuntu Server
To easily deploy this on an Ubuntu server, you can use `gunicorn` to run the Flask application.

1. SSH into your Ubuntu server and copy this folder.
2. Install Python, pip, and venv:
   ```bash
   sudo apt update
   sudo apt install python3 python3-pip python3-venv
   ```
3. Create and activate a virtual environment:
   ```bash
   python3 -m venv venv
   source venv/bin/activate
   ```
4. Install dependencies plus `gunicorn` for a production server:
   ```bash
   pip install -r requirements.txt gunicorn
   ```
5. Run the application using Gunicorn:
   ```bash
   gunicorn -w 4 -b 0.0.0.0:5000 app:app
   ```
6. Optionally, you can set up a reverse proxy using Nginx to serve the app on port 80/443.
