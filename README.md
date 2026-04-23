# Agent Backend

Next-generation multi-exchange copy trading system powered by AI.

## Features

- **Multi-exchange Support**: Unified interface for multiple trading platforms
- **AI-Powered Trading**: Intelligent decision making with Claude/OpenAI integration
- **Copy Trading**: Follow and replicate trades from expert traders
- **Polymarket Integration**: Prediction market support via CLOB client
- **Telegram Bot**: Real-time notifications and remote control
- **Kelly Criterion**: Optimal position sizing with mathematical risk management
- **Async Architecture**: High-performance async/await throughout the stack

## Tech Stack

| Category | Technology |
|----------|-----------|
| Framework | FastAPI + Uvicorn |
| Database | PostgreSQL + SQLAlchemy (async) |
| Cache | Redis |
| Blockchain | Web3.py, eth-account |
| Prediction Markets | py_clob_client (Polymarket) |
| AI/ML | Anthropic Claude, OpenAI |
| Messaging | Telegram Bot API |

## Prerequisites

- Python >= 3.11
- PostgreSQL >= 14
- Redis >= 7
- Docker (optional)

## Quick Start

### 1. Clone & Install

```bash
git clone https://github.com/eating-and-drinking/Polymarket_Agent.git
cd Polymarket_Agent

# Create virtual environment
python -m venv venv
source venv/bin/activate  # Linux/Mac
# or
venv\Scripts\activate  # Windows

# Install dependencies
pip install -r requirements.txt
```

### 2. Configure Environment

```bash
cp .env.example .env
# Edit .env with your settings
```

### 3. Run Database Migrations

```bash
# Apply SQL migrations
psql -U your_user -d your_database < migrations/001_core_tables.sql
psql -U your_user -d your_database < migrations/002_alter_tables.sql
```

### 4. Start the Server

```bash
# Development mode
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

# Production mode
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 4
```

## Docker Deployment

```bash
# Build and run
docker build -t folus-backend .
docker run -d \
  -p 8000:8000 \
  -v $(pwd)/uploads:/app/uploads \
  -v $(pwd)/logs:/app/logs \
  --env-file .env \
  folus-backend
```

## Project Structure

```
Folus_backend/
├── app/              # Main application
│   ├── kelly/        # Kelly criterion module
│   │   ├── api/      # REST endpoints
│   │   └── services/ # Business logic & agents
│   └── core/         # Core configurations
├── executor/         # Trade execution engine
├── follower/         # Copy trading follower
├── migrations/       # Database migrations
├── scripts/          # Utility scripts
├── tests/            # Test suite
└── uploads/          # User uploads
```

## API Documentation

Once the server is running, access:

- Swagger UI: http://localhost:8000/docs
- ReDoc: http://localhost:8000/redoc

## Testing

```bash
# Run all tests
pytest

# Run with coverage
pytest --cov=app tests/

# Run specific test file
pytest tests/test_example.py
```

## License

MIT License

## Author

[eating-and-drinking](https://github.com/eating-and-drinking)
