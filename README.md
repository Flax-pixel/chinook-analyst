# Chinook Music Analyst

An AI-powered analytics assistant that lets you ask questions about the Chinook music store database in plain English and instantly receive answers, auto-generated charts, and the underlying SQL — no coding or SQL knowledge required.

---

## Motivation

Built to eliminate the need for SQL expertise when exploring a dataset. The goal was to make data insights accessible to anyone by letting them interact with a database through natural language instead of writing queries.

---

## Features

- **Natural language querying** — ask any question about the data in plain English
- **Auto-generated charts** — automatically produces bar, line, and pie charts where relevant
- **Multi-step reasoning** — breaks complex questions into sub-questions and combines the results
- **Anomaly detection** — flags when a result is significantly above or below the historical average
- **Result validation** — checks answers for logical errors before displaying
- **Question bank** — learns from past questions to improve future SQL generation
- **Self-correcting SQL** — retries up to 3 times if a query fails, passing the error back to the LLM
- **Dashboard tab** — pre-built overview of key metrics (revenue, customers, top artists, genres)
- **Dataset flexibility** — easily switch to any dataset by swapping the CSV files and updating the schema prompt, making the tool adaptable beyond the Chinook database

---

## Tech Stack

- **LLM:** Llama 3.3 70B via Groq API
- **Database:** DuckDB (queries CSVs exported from Chinook SQLite)
- **Frontend:** Streamlit
- **Charts:** Plotly Express
- **Language:** Python

---

## Project Structure

```
chinook-analyst/
│
├── analyst.py            # Main application — UI, query pipeline, chart builder
├── Chinook.py            # Exports Chinook SQLite tables to CSVs for DuckDB
├── Chinook_Sqlite.sql    # Chinook database schema and data
├── chinook.db            # SQLite database file
├── question_bank.json    # Saved past questions and SQL for few-shot examples
├── .env.example          # Template for environment variables
└── README.md
```

---

## How It Works

```
User types plain English question
            ↓
    Question Router — is it multistep? comparison? visual only?
            ↓
    Groq LLM + System Prompt — schema + semantic layer + question bank examples
            ↓
    DuckDB — executes SQL against CSV files
            ↓
    Validation — checks result makes sense
            ↓
    Anomaly Detection — compares to historical average
            ↓
    Groq LLM — turns result into plain English answer
            ↓
    Chart Builder — auto generates chart if relevant
            ↓
    Streamlit UI — displays answer + chart + data + SQL
```

---

## Setup

**1. Clone the repo:**
```bash
git clone https://github.com/Flax-pixel/chinook-analyst.git
cd chinook-analyst
```

**2. Install dependencies:**
```bash
pip install streamlit duckdb groq plotly pandas
```

**3. Set your Groq API key:**
```bash
cp .env.example .env
# Add your Groq API key to .env
```

Or set it directly:
```bash
export GROQ_API_KEY=your_key_here
```

**4. Export the database to CSVs:**
```bash
python Chinook.py
```

**5. Run the app:**
```bash
streamlit run analyst.py
```

---

## Example Questions

- *"Which artist has generated the most revenue?"*
- *"Show the revenue trend over the years"*
- *"Who are the top 5 customers by spending and what country are they from?"*
- *"Compare USA vs Canada total revenue"*
- *"For each country show the top spending customer"*
- *"Pie chart of genres by purchases"*

---

## Limitations & Future Work

- Upgrading to a more capable LLM (e.g. GPT-4o or Claude) would improve SQL accuracy on complex queries
- Currently only supports the Chinook database — generalising to arbitrary uploaded datasets would make it more flexible
- Adding user authentication and multi-dataset support would make it production-ready

---

## Built With

Python · Streamlit · DuckDB · Groq · Plotly · Llama 3.3 70B
