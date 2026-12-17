from pathlib import Path
from langgraph.checkpoint.sqlite import SqliteSaver

def build_sqlite_checkpointer(database_path: str = "./data/langgraph_checkpoints.sqlite"):
    path = Path(database_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # SqliteSaver is a context manager; keep it open for the compiled graph's lifetime.
    return SqliteSaver.from_conn_string(str(path))
