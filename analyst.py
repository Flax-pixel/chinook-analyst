import streamlit as st
import duckdb
import os
import glob
import re
import json
import plotly.express as px
from groq import Groq
import os
# ── Config ────────────────────────────────────────────────────────────────────

CSV_DIR = "csvs"
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = "llama-3.3-70b-versatile"
QUESTION_BANK_FILE = "question_bank.json"

client = Groq(api_key=GROQ_API_KEY)

st.set_page_config(page_title="Chinook Analyst", page_icon="🎵", layout="centered")

st.markdown("""
<style>
    .block-container { padding-top: 3rem; padding-bottom: 6rem; max-width: 760px; }
    [data-testid="stSidebar"] { display: none; }
</style>
""", unsafe_allow_html=True)

# ── Semantic layer ────────────────────────────────────────────────────────────

SEMANTIC_LAYER = """
METRIC DEFINITIONS (always use these exact calculations):
- total revenue: ROUND(SUM(Total), 2) from Invoice table
- revenue per customer: ROUND(SUM(i.Total), 2) grouped by c.CustomerId
- top customer: customer with highest SUM(Invoice.Total)
- purchases / times purchased: COUNT(il.TrackId) from InvoiceLine
- most popular: highest COUNT of purchases
- average order value: ROUND(AVG(Total), 2) from Invoice

GROUPING RULES (always follow these):
- Customer name/country alongside aggregation: GROUP BY c.CustomerId only, wrap FirstName/LastName/Country/Email in ANY_VALUE()
- Artist name alongside aggregation: GROUP BY ar.ArtistId only, wrap ar.Name in ANY_VALUE()
- Album title alongside aggregation: GROUP BY al.AlbumId only, wrap al.Title in ANY_VALUE()
- Genre name alongside aggregation: GROUP BY g.GenreId only, wrap g.Name in ANY_VALUE()
- Employee name alongside aggregation: GROUP BY e.EmployeeId only, wrap FirstName/LastName in ANY_VALUE()

TOP-N PER GROUP RULE:
- When asked for top X per group or for each Y show the best Z, ALWAYS use:
WITH ranked AS (
    SELECT ..., ROW_NUMBER() OVER (PARTITION BY <group_col> ORDER BY <metric> DESC) AS rn
    FROM ... GROUP BY <id_col>, <group_col>
)
SELECT * FROM ranked WHERE rn = 1;

NAME JOINING RULE (critical):
- Always JOIN to name tables to show human-readable names not IDs
- For albums: JOIN to Album table to get Title, alias as album_name
- For artists: JOIN to Artist table to get Name, alias as artist_name
- For genres: JOIN to Genre table to get Name, alias as genre_name
- Never return raw ID columns as the primary label in results
"""

# ── Question bank ─────────────────────────────────────────────────────────────

def load_question_bank():
    if os.path.exists(QUESTION_BANK_FILE):
        with open(QUESTION_BANK_FILE, "r") as f:
            return json.load(f)
    return []

def save_to_question_bank(question, sql, answer):
    bank = load_question_bank()
    for entry in bank:
        if entry["question"].lower() == question.lower():
            return
    bank.append({"question": question, "sql": sql, "answer": answer})
    with open(QUESTION_BANK_FILE, "w") as f:
        json.dump(bank, f, indent=2)

def get_relevant_examples(question, bank, max_examples=3):
    if not bank:
        return ""
    question_words = set(question.lower().split())
    scored = []
    for entry in bank:
        entry_words = set(entry["question"].lower().split())
        score = len(question_words & entry_words)
        if score > 0:
            scored.append((score, entry))
    scored.sort(key=lambda x: x[0], reverse=True)
    top = scored[:max_examples]
    if not top:
        return ""
    examples = "\nRelevant past questions that worked:\n"
    for _, entry in top:
        examples += f"Q: {entry['question']}\nA: {entry['sql']}\n\n"
    return examples

# ── Schema ────────────────────────────────────────────────────────────────────

@st.cache_resource
def load_schema():
    con = duckdb.connect()
    schema_lines, sample_lines = [], []
    for path in glob.glob(os.path.join(CSV_DIR, "*.csv")):
        table = os.path.splitext(os.path.basename(path))[0]
        con.execute(f"CREATE VIEW {table} AS SELECT * FROM read_csv_auto('{path}')")
        cols = con.execute(f"DESCRIBE {table}").fetchall()
        schema_lines.append(f"- {table}({', '.join(f'{c[0]} ({c[1]})' for c in cols)})")
        sample = con.execute(f"SELECT * FROM {table} LIMIT 2").fetchdf()
        sample_lines.append(f"{table}:\n{sample.to_string(index=False)}\n")
    return con, "\n".join(schema_lines), "\n".join(sample_lines)


def build_system_prompt(schema_text, sample_text, extra_examples=""):
    return f"""You are an expert SQL analyst working with a music store database (Chinook).
Write a single DuckDB SQL query that answers the user's question.

STRICT RULES:
- Output ONLY the raw SQL query. Nothing else.
- No explanations, no markdown, no backticks, no comments, no lines starting with # or --.
- End every query with a semicolon.
- For revenue/monetary values always use ROUND(..., 2).
- Always ORDER BY the most relevant metric DESC unless stated otherwise.
- Always JOIN to name tables to get human readable names not IDs.

{SEMANTIC_LAYER}

Schema:
{schema_text}

Sample data:
{sample_text}

Examples:
Q: how many customers are there
A: SELECT COUNT(*) AS total_customers FROM Customer;

Q: which artist has the most tracks
A: SELECT a.ArtistId, ANY_VALUE(a.Name) AS artist_name, COUNT(t.TrackId) AS track_count FROM Artist a JOIN Album al ON a.ArtistId = al.ArtistId JOIN Track t ON al.AlbumId = t.AlbumId GROUP BY a.ArtistId ORDER BY track_count DESC LIMIT 1;

Q: total revenue by country
A: SELECT BillingCountry AS country, ROUND(SUM(Total), 2) AS total_revenue FROM Invoice GROUP BY BillingCountry ORDER BY total_revenue DESC;

Q: what was total revenue in 2013
A: SELECT ROUND(SUM(Total), 2) AS total_revenue FROM Invoice WHERE YEAR(InvoiceDate) = 2013;

Q: what is the most purchased track
A: SELECT t.TrackId, ANY_VALUE(t.Name) AS track_name, COUNT(il.TrackId) AS purchases FROM InvoiceLine il JOIN Track t ON il.TrackId = t.TrackId GROUP BY il.TrackId ORDER BY purchases DESC LIMIT 1;

Q: who are the top 5 customers by spending and what country are they from
A: SELECT c.CustomerId, ANY_VALUE(c.FirstName) AS first_name, ANY_VALUE(c.LastName) AS last_name, ANY_VALUE(c.Country) AS country, ROUND(SUM(i.Total), 2) AS total_spent FROM Customer c JOIN Invoice i ON c.CustomerId = i.CustomerId GROUP BY c.CustomerId ORDER BY total_spent DESC LIMIT 5;

Q: which customers have spent more than 40 dollars
A: SELECT c.CustomerId, ANY_VALUE(c.FirstName) AS first_name, ANY_VALUE(c.LastName) AS last_name, ROUND(SUM(i.Total), 2) AS total_spent FROM Customer c JOIN Invoice i ON c.CustomerId = i.CustomerId GROUP BY c.CustomerId HAVING total_spent > 40 ORDER BY total_spent DESC;

Q: which employee has generated the most revenue through their customers
A: SELECT e.EmployeeId, ANY_VALUE(e.FirstName) AS first_name, ANY_VALUE(e.LastName) AS last_name, ROUND(SUM(i.Total), 2) AS total_revenue FROM Employee e JOIN Customer c ON e.EmployeeId = c.SupportRepId JOIN Invoice i ON c.CustomerId = i.CustomerId GROUP BY e.EmployeeId ORDER BY total_revenue DESC LIMIT 1;

Q: compare USA vs Canada total revenue
A: SELECT BillingCountry AS country, ROUND(SUM(Total), 2) AS total_revenue FROM Invoice WHERE BillingCountry IN ('USA', 'Canada') GROUP BY BillingCountry ORDER BY total_revenue DESC;

Q: compare the sales of album 1 and 27
A: SELECT ANY_VALUE(al.Title) AS album_name, ROUND(SUM(il.UnitPrice * il.Quantity), 2) AS total_sales FROM InvoiceLine il JOIN Track t ON il.TrackId = t.TrackId JOIN Album al ON t.AlbumId = al.AlbumId WHERE al.AlbumId IN (1, 27) GROUP BY al.AlbumId ORDER BY total_sales DESC;

Q: for each country show the top spending customer and how much they spent
A: WITH customer_spending AS (SELECT ANY_VALUE(c.FirstName) AS first_name, ANY_VALUE(c.LastName) AS last_name, ANY_VALUE(c.Country) AS country, ROUND(SUM(i.Total), 2) AS total_spent, ROW_NUMBER() OVER (PARTITION BY c.Country ORDER BY SUM(i.Total) DESC) AS rn FROM Customer c JOIN Invoice i ON c.CustomerId = i.CustomerId GROUP BY c.CustomerId, c.Country) SELECT country, first_name, last_name, total_spent FROM customer_spending WHERE rn = 1 ORDER BY total_spent DESC;
{extra_examples}
"""

# ── SQL helpers ───────────────────────────────────────────────────────────────

def clean_sql(raw):
    raw = re.sub(r"```sql|```", "", raw, flags=re.IGNORECASE)
    lines = [l for l in raw.strip().splitlines()
             if not l.strip().startswith("#")
             and not l.strip().startswith("--")
             and not re.match(r"^(question:|answer:|sql:|here is|note:)", l.strip(), re.IGNORECASE)]
    sql = " ".join(lines).strip()
    # extract from WITH or SELECT
    match = re.search(r"((?:WITH\s+\w+\s+AS\s*\(|SELECT\s).+?;)", sql, re.IGNORECASE | re.DOTALL)
    if match:
        sql = match.group(1)
    return sql.strip()


def generate_sql(question, system_prompt, history, error_context=None):
    messages = [{"role": "system", "content": system_prompt}]
    for h in history[-4:]:
        messages.append({"role": "user", "content": h["question"]})
        messages.append({"role": "assistant", "content": h["sql"]})
    if error_context:
        messages.append({"role": "user", "content": question})
        messages.append({"role": "assistant", "content": error_context["sql"]})
        messages.append({"role": "user", "content": f"That SQL failed with error: {error_context['error']}. Fix the SQL and return only the corrected query."})
    else:
        messages.append({"role": "user", "content": question})
    r = client.chat.completions.create(model=GROQ_MODEL, messages=messages, temperature=0)
    return clean_sql(r.choices[0].message.content.strip())


def run_query(con, sql):
    return con.execute(sql).fetchdf()


# ── Multi-step reasoning ──────────────────────────────────────────────────────

def is_multistep(question):
    """Detect questions that require multiple queries to answer."""
    keywords = ["and how many", "and what", "and which", "and where",
                "who also", "that also", "before converting", "before purchasing",
                "among those", "of those", "of them", "from those"]
    return any(k in question.lower() for k in keywords)


def plan_steps(question, system_prompt):
    """Ask the LLM to break a complex question into sub-questions."""
    r = client.chat.completions.create(
        model=GROQ_MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"""Break this question into sequential sub-questions that can each be answered with one SQL query:
"{question}"

Rules:
- Output ONLY a JSON array of strings. Nothing else.
- Each string is a self-contained sub-question.
- Maximum 3 sub-questions.
- Later sub-questions can reference results from earlier ones.
- Example output: ["which customers bought rock tracks", "of those customers, how many are from USA"]

Output the JSON array only:"""}
        ],
        temperature=0
    )
    raw = r.choices[0].message.content.strip()
    try:
        raw = re.sub(r"```json|```", "", raw).strip()
        steps = json.loads(raw)
        if isinstance(steps, list) and all(isinstance(s, str) for s in steps):
            return steps
    except Exception:
        pass
    return [question]  # fallback to single step


def execute_multistep(question, con, full_prompt, history):
    steps = plan_steps(question, full_prompt)

    if len(steps) <= 1:
        return None, None, None

    step_results = []
    step_sqls = []
    context = ""

    for i, step in enumerate(steps):
        step_question = step
        if context:
            step_question = f"{step}\nContext from previous steps:\n{context}"

        error_context = None
        result_df = None
        sql = None

        for attempt in range(3):
            try:
                sql = generate_sql(step_question, full_prompt, history, error_context)
                result_df = run_query(con, sql)
                break
            except Exception as e:
                error_context = {"sql": sql, "error": str(e)}

        if result_df is None:
            break

        step_results.append(result_df)
        step_sqls.append(sql)
        context += f"Step {i+1} ({step}):\n{result_df.to_string(index=False)}\n\n"

    if not step_results:
        return None, None, None

    # prefer dataframe that has a revenue/total/sales column
    revenue_dfs = [df for df in step_results
                    if any("revenue" in c.lower() or "total" in c.lower() or "sales" in c.lower()
                            for c in df.columns)]
    if revenue_dfs:
        primary_df = revenue_dfs[-1]
    else:
        primary_df = max(step_results, key=lambda df: len(df.columns))
    final_sql = " -- STEP ".join(step_sqls)

    all_results = "\n\n".join([
        f"Sub-question {i+1}: {steps[i]}\nResult:\n{df.to_string(index=False)}"
        for i, df in enumerate(step_results)
    ])

    r = client.chat.completions.create(
        model=GROQ_MODEL,
        messages=[{"role": "user", "content": f"""A user asked: "{question}"

The question was broken into steps and here are all the results:
{all_results}

Rules:
- Write a single cohesive answer that addresses the original question.
- Use ONLY what is in the results above.
- Maximum 2 sentences. Be direct and answer both parts of the question.
- First sentence: answer the count or list part. Second sentence: answer the filter or breakdown part.
- Never list individual numeric values or perform arithmetic like $x + $y + $z in your response.
- If asked to list people, places, or names, list them normally.
- If a numeric result needs summarising, state the total or average — never enumerate individual amounts.
- Prefix monetary values with $. No backticks, no bullet points."""}],
        temperature=0
    )
    answer = r.choices[0].message.content.strip()
    answer = answer.replace("`", "")
    answer = re.sub(r"\s{2,}", " ", answer)

    return primary_df, final_sql, answer


# ── Anomaly detection ─────────────────────────────────────────────────────────

def detect_anomaly(question, result_df, con, full_prompt):
    if result_df is None or len(result_df) != 1 or len(result_df.columns) > 2:
        return None

    num_cols = result_df.select_dtypes(include="number").columns.tolist()
    if not num_cols:
        return None

    q = question.lower()
    time_keywords = ["in 2021", "in 2022", "in 2023", "in 2024", "in 2025",
                     "last year", "this year"]
    if not any(k in q for k in time_keywords):
        return None

    metric_col = num_cols[0]
    current_value = float(result_df[metric_col].iloc[0])

    # detect which year was asked about
    year_match = re.search(r"in (\d{4})", q)
    if not year_match:
        return None
    asked_year = year_match.group(1)

    # determine what metric to average based on the question
    if "revenue" in q or "total" in q:
        avg_sql = f"""SELECT ROUND(AVG(yearly_total), 2) AS historical_avg
            FROM (SELECT YEAR(InvoiceDate) AS yr, ROUND(SUM(Total), 2) AS yearly_total
                  FROM Invoice GROUP BY yr
                  HAVING yr != {asked_year}) t;"""
    elif "invoice" in q or "invoices" in q:
        avg_sql = f"""SELECT ROUND(AVG(yearly_count), 2) AS historical_avg
            FROM (SELECT YEAR(InvoiceDate) AS yr, COUNT(*) AS yearly_count
                  FROM Invoice GROUP BY yr
                  HAVING yr != {asked_year}) t;"""
    else:
        return None

    try:
        avg_df = run_query(con, avg_sql)
        if len(avg_df) == 1 and "historical_avg" in avg_df.columns:
            historical_avg = float(avg_df["historical_avg"].iloc[0])
            if historical_avg == 0:
                return None
            pct_diff = ((current_value - historical_avg) / historical_avg) * 100
            if abs(pct_diff) >= 15:
                direction = "above" if pct_diff > 0 else "below"
                return f"📊 This is {abs(pct_diff):.1f}% {direction} the historical average of ${historical_avg:,.2f}."
    except Exception:
        pass
    return None


# ── Result validation ─────────────────────────────────────────────────────────

def validate_result(question, df):
    if df is None:
        return False, "Query returned no data"
    if len(df) == 0:
        return False, "Query returned no results"
    q = question.lower()
    if "how many" in q:
        if len(df) == 1 and len(df.columns) == 1:
            val = df.iloc[0, 0]
            if isinstance(val, (int, float)) and val < 0:
                return False, "Count returned a negative number"
    if "revenue" in q or "spent" in q or "total" in q:
        for col in df.select_dtypes(include="number").columns:
            if df[col].min() < 0:
                return False, f"Column '{col}' has negative values"
    top_match = re.search(r"top\s+(\d+)", q)
    if top_match:
        n = int(top_match.group(1))
        if len(df) > n and len(df.columns) <= 2:
            return False, f"Query returned {len(df)} rows but only top {n} were requested"
    return True, None


# ── Chart builder ─────────────────────────────────────────────────────────────

def make_chart(question, df):
    if df is None or len(df) < 2 or len(df.columns) < 2:
        return None

    visual_keywords = ["chart", "plot", "graph", "visualize", "visualise",
                       "show", "draw", "bar chart", "line chart", "pie chart"]
    explicit = any(k in question.lower() for k in visual_keywords)

    auto_keywords = ["by country", "by genre", "by year", "by month", "by artist",
                     "each country", "each genre", "each year", "top", "trend",
                     "over time", "year over year", "revenue", "highest", "lowest",
                     "ranking", "most", "best", "breakdown", "compare", "vs"]
    auto = any(k in question.lower() for k in auto_keywords)

    if not explicit and not auto:
        return None

    df = df.copy()
    num_cols = df.select_dtypes(include="number").columns.tolist()
    txt_cols = df.select_dtypes(include="object").columns.tolist()

    metric_keywords = ["revenue", "total", "sales", "count", "purchases",
                       "spent", "amount", "price", "quantity", "track"]
    id_keywords = ["id", "key", "code"]

    if txt_cols and num_cols:
        x = txt_cols[0]
        metric_cols = [c for c in num_cols if any(k in c.lower() for k in metric_keywords)]
        non_id_cols = [c for c in num_cols if not any(k in c.lower() for k in id_keywords)]
        if metric_cols:
            y = metric_cols[0]
        elif non_id_cols:
            y = non_id_cols[0]
        else:
            y = num_cols[-1]
        is_time = any(k in x.lower() for k in ["year", "month", "date"])

    elif len(num_cols) >= 2:
        x_orig = num_cols[0]
        y = num_cols[1]
        df["_label"] = df[x_orig].astype(int).astype(str)
        x = "_label"
        is_time = any(k in x_orig.lower() for k in ["year", "month", "date"])

    else:
        return None

    q = question.lower()

    try:
        if "pie" in q:
            fig = px.pie(df, names=x, values=y, hole=0.4)
        elif "line" in q or is_time or "trend" in q or "over time" in q:
            fig = px.line(df, x=x, y=y, markers=True, line_shape="spline")
        elif len(df) > 5:
            fig = px.bar(df, x=y, y=x, orientation="h")
        else:
            fig = px.bar(df, x=x, y=y)

        fig.update_layout(
            margin=dict(l=0, r=0, t=20, b=0),
            plot_bgcolor="rgba(0,0,0,0)",
            paper_bgcolor="rgba(0,0,0,0)",
            xaxis_title=None,
            yaxis_title=None
        )
        return fig
    except Exception as e:
        print(f"Chart error: {e}")
        return None


def is_visual_only(question):
    keywords = ["chart", "plot", "graph", "visualize", "visualise", "draw",
                "bar chart", "line chart", "pie chart"]
    return any(k in question.lower() for k in keywords)


def is_comparison(question):
    return any(k in question.lower() for k in
               ["compare", " vs ", "versus", "difference between", "side by side"])


def answer_in_plain_english(question, result_df):
    r = client.chat.completions.create(
        model=GROQ_MODEL,
        messages=[{"role": "user", "content": f"""A user asked: "{question}"
Result: {result_df.to_string(index=False)}

Rules:
- Use ONLY what is in the result. Do not infer anything.
- Never use bullet points, numbered lists, or markdown tables.
- Never use pipe characters or backticks anywhere in your response.
- Write in plain prose only. Maximum 2 sentences. No repetition.
- Each sentence must add new information. Never restate what was already said.
- For trend data mention the highest and lowest values and overall direction once only.
- Prefix monetary values with $. Never add billion, million, or thousand after numbers.
- If the result is empty, simply say no results were found in plain English. Never mention column names.    
- No SQL, no technical terms."""}],
        temperature=0
    )
    answer = r.choices[0].message.content.strip()
    answer = re.sub(r"`+([^`\n]+)`+[,.]?", r"\1", answer)
    answer = re.sub(r"<code>(.*?)</code>", r"\1", answer, flags=re.DOTALL)
    answer = re.sub(r"\b(billion|million|thousand)\b", "", answer, flags=re.IGNORECASE)
    answer = re.sub(r"\|[^\n]+\|", "", answer)
    answer = re.sub(r"-{2,}", "", answer)
    answer = answer.replace("`", "")
    answer = re.sub(r"\s{2,}", " ", answer)
    return answer.strip()


# ── Dashboard ─────────────────────────────────────────────────────────────────

@st.cache_data
def load_dashboard(_con):
    total_revenue = _con.execute("SELECT ROUND(SUM(Total),2) FROM Invoice").fetchone()[0]
    total_customers = _con.execute("SELECT COUNT(*) FROM Customer").fetchone()[0]
    total_tracks = _con.execute("SELECT COUNT(*) FROM Track").fetchone()[0]
    total_invoices = _con.execute("SELECT COUNT(*) FROM Invoice").fetchone()[0]
    by_country = _con.execute("""SELECT BillingCountry AS Country, ROUND(SUM(Total),2) AS Revenue
        FROM Invoice GROUP BY BillingCountry ORDER BY Revenue DESC LIMIT 10""").fetchdf()
    by_year = _con.execute("""SELECT CAST(YEAR(InvoiceDate) AS VARCHAR) AS Year, ROUND(SUM(Total),2) AS Revenue
        FROM Invoice GROUP BY Year ORDER BY Year""").fetchdf()
    genres = _con.execute("""SELECT g.Name AS Genre, COUNT(il.TrackId) AS Purchases
        FROM InvoiceLine il JOIN Track t ON il.TrackId=t.TrackId
        JOIN Genre g ON t.GenreId=g.GenreId GROUP BY g.Name ORDER BY Purchases DESC LIMIT 8""").fetchdf()
    artists = _con.execute("""SELECT ar.Name AS Artist, ROUND(SUM(il.UnitPrice*il.Quantity),2) AS Revenue
        FROM InvoiceLine il JOIN Track t ON il.TrackId=t.TrackId
        JOIN Album al ON t.AlbumId=al.AlbumId JOIN Artist ar ON al.ArtistId=ar.ArtistId
        GROUP BY ar.Name ORDER BY Revenue DESC LIMIT 10""").fetchdf()
    return total_revenue, total_customers, total_tracks, total_invoices, by_country, by_year, genres, artists


# ── Render assistant message ──────────────────────────────────────────────────

def render_assistant(msg):
    if msg.get("content"):
        st.text(msg["content"])

    if msg.get("anomaly"):
        st.info(msg["anomaly"])

    if msg.get("chart_data") is not None:
        fig = make_chart(msg["chart_data"]["question"], msg["chart_data"]["df"])
        if fig is not None:
            st.plotly_chart(fig, use_container_width=True, key=f"chart_{msg['id']}")

    if msg.get("df") is not None:
        with st.expander("Show data"):
            st.dataframe(msg["df"], use_container_width=True)
            st.download_button("Download CSV", msg["df"].to_csv(index=False).encode(),
                               "result.csv", key=f"dl_{msg['id']}")

    if msg.get("sql"):
        with st.expander("Show SQL"):
            st.code(msg["sql"], language="sql")

    if msg.get("warning"):
        st.warning(msg["warning"])


# ── Process question ──────────────────────────────────────────────────────────

def process_question(user_input, con, system_prompt):
    result_df = None
    sql = None
    last_error = None
    warning = None
    anomaly = None

    bank = load_question_bank()
    extra_examples = get_relevant_examples(user_input, bank)
    full_prompt = build_system_prompt(schema_text, sample_text, extra_examples)

    # ── Multi-step reasoning ──────────────────────────────────────────────────
    if is_multistep(user_input):
        ms_df, ms_sql, ms_answer = execute_multistep(
            user_input, con, full_prompt, st.session_state.sql_history
        )
        if ms_df is not None:
            st.session_state.sql_history.append({"question": user_input, "sql": ms_sql or ""})
            test_fig = make_chart(user_input, ms_df)
            has_chart = test_fig is not None
            return {
                "role": "assistant",
                "content": ms_answer,
                "df": ms_df,
                "sql": ms_sql,
                "chart_data": {"question": user_input, "df": ms_df} if has_chart else None,
                "warning": None,
                "anomaly": None
            }

    # ── Comparison ────────────────────────────────────────────────────────────
    if is_comparison(user_input):
        r = client.chat.completions.create(
            model=GROQ_MODEL,
            messages=[
                {"role": "system", "content": full_prompt},
                {"role": "user", "content": f"""The user wants a comparison: "{user_input}"
Write a SINGLE DuckDB SQL query that shows both sides in one result table.
CRITICAL RULES:
- Always JOIN to name tables to show names not IDs.
- For albums: JOIN to Album table, get Title as album_name, GROUP BY AlbumId, wrap Title in ANY_VALUE().
- For artists: JOIN to Artist table, get Name as artist_name, GROUP BY ArtistId, wrap Name in ANY_VALUE().
- For genres: JOIN to Genre table, get Name as genre_name, GROUP BY GenreId, wrap Name in ANY_VALUE().
- Use WHERE IN to filter both sides. Never use CASE statements to pivot.
- Return ONLY the SQL query. Nothing else."""}
            ],
            temperature=0
        )
        sql = clean_sql(r.choices[0].message.content.strip())
        try:
            result_df = run_query(con, sql)
        except Exception as e:
            last_error = str(e)

    # ── Standard question with self-correction ────────────────────────────────
    else:
        error_context = None
        for attempt in range(3):
            try:
                sql = generate_sql(user_input, full_prompt, st.session_state.sql_history, error_context)
                result_df = run_query(con, sql)
                last_error = None
                break
            except Exception as e:
                last_error = str(e)
                error_context = {"sql": sql, "error": last_error}

    if result_df is not None:
        valid, validation_msg = validate_result(user_input, result_df)
        if not valid:
            warning = f"⚠️ {validation_msg}"

        st.session_state.sql_history.append({"question": user_input, "sql": sql})

        test_fig = make_chart(user_input, result_df)
        has_chart = test_fig is not None

        if is_visual_only(user_input) and has_chart:
            answer = ""
        else:
            answer = answer_in_plain_english(user_input, result_df)

        # ── Anomaly detection ─────────────────────────────────────────────────
        anomaly = detect_anomaly(user_input, result_df, con, full_prompt)

        if valid and sql and answer:
            save_to_question_bank(user_input, sql, answer)

        return {
            "role": "assistant",
            "content": answer,
            "df": result_df,
            "sql": sql,
            "chart_data": {"question": user_input, "df": result_df} if has_chart else None,
            "warning": warning,
            "anomaly": anomaly
        }
    else:
        return {
            "role": "assistant",
            "content": f"Sorry, I couldn't answer that. Error: {last_error}",
            "df": None, "sql": None, "chart_data": None, "warning": None, "anomaly": None
        }


# ── Session init ──────────────────────────────────────────────────────────────

for key, default in [("messages", []), ("sql_history", []), ("pending", None), ("processing", False)]:
    if key not in st.session_state:
        st.session_state[key] = default

con, schema_text, sample_text = load_schema()
system_prompt = build_system_prompt(schema_text, sample_text)

# ── Header ────────────────────────────────────────────────────────────────────

st.markdown("## Chinook Music Analyst")
st.markdown("Ask anything about the music store in plain English.")
st.divider()

tab1, tab2 = st.tabs(["Chat", "Dashboard"])

# ═══════════════════════════════════════════════════════
# TAB 1 — CHAT
# ═══════════════════════════════════════════════════════

with tab1:

    if not st.session_state.messages:
        suggestions = [
            "which artist has generated the most revenue",
            "what are the top 5 genres by total sales",
            "who are the top 5 customers by spending",
            "compare USA vs Canada total revenue",
            "show the revenue trend over the years",
            "pie chart of genres by purchases"
        ]
        cols = st.columns(3)
        for i, s in enumerate(suggestions):
            if cols[i % 3].button(s, use_container_width=True, key=f"sug_{i}"):
                st.session_state.pending = s
                st.rerun()
        st.markdown("")

    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            if msg["role"] == "user":
                st.markdown(msg["content"])
            else:
                render_assistant(msg)

    user_input = st.chat_input("Ask anything about the data...")
    if st.session_state.pending:
        user_input = st.session_state.pending
        st.session_state.pending = None

    if user_input and not st.session_state.processing:
        st.session_state.processing = True
        msg_id = len(st.session_state.messages)

        st.session_state.messages.append({
            "role": "user", "content": user_input, "id": msg_id
        })

        with st.spinner("Thinking..."):
            response = process_question(user_input, con, system_prompt)
            response["id"] = msg_id + 1
            st.session_state.messages.append(response)

        st.session_state.processing = False
        st.rerun()

# ═══════════════════════════════════════════════════════
# TAB 2 — DASHBOARD
# ═══════════════════════════════════════════════════════

with tab2:
    st.markdown("## Overview")
    total_revenue, total_customers, total_tracks, total_invoices, \
    by_country, by_year, genres, artists = load_dashboard(con)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Total Revenue", f"${total_revenue:,.2f}")
    m2.metric("Customers", total_customers)
    m3.metric("Tracks", total_tracks)
    m4.metric("Invoices", total_invoices)

    st.divider()

    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Top 10 countries by revenue**")
        f1 = px.bar(by_country, x="Revenue", y="Country", orientation="h",
                    color="Revenue", color_continuous_scale="Blues")
        f1.update_layout(showlegend=False, coloraxis_showscale=False,
                         margin=dict(l=0, r=0, t=10, b=0),
                         plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)",
                         xaxis_title=None, yaxis_title=None)
        st.plotly_chart(f1, use_container_width=True, key="dash_country")

    with c2:
        st.markdown("**Revenue over the years**")
        f2 = px.line(by_year, x="Year", y="Revenue", markers=True, line_shape="spline")
        f2.update_layout(margin=dict(l=0, r=0, t=10, b=0),
                         plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)",
                         xaxis_title=None, yaxis_title=None)
        st.plotly_chart(f2, use_container_width=True, key="dash_year")

    st.divider()

    c3, c4 = st.columns(2)
    with c3:
        st.markdown("**Top genres by purchases**")
        f3 = px.pie(genres, names="Genre", values="Purchases", hole=0.4)
        f3.update_layout(margin=dict(l=0, r=0, t=10, b=0), paper_bgcolor="rgba(0,0,0,0)")
        st.plotly_chart(f3, use_container_width=True, key="dash_genre")

    with c4:
        st.markdown("**Top 10 artists by revenue**")
        f4 = px.bar(artists, x="Revenue", y="Artist", orientation="h",
                    color="Revenue", color_continuous_scale="Greens")
        f4.update_layout(showlegend=False, coloraxis_showscale=False,
                         margin=dict(l=0, r=0, t=10, b=0),
                         plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)",
                         xaxis_title=None, yaxis_title=None)
        st.plotly_chart(f4, use_container_width=True, key="dash_artist")