import csv
import io
import statistics
from typing import Annotated, Literal

from mistralai import agents
from pydantic import BaseModel, Field

MAX_CSV_CHARS = 5_000_000
MAX_STORED_ROWS = 100_000
MAX_RESULT_ROWS = 100

FilterOperator = Literal[
    "eq", "ne", "gt", "ge", "lt", "le", "contains", "not_contains", "in", "not_in"
]
AggFunction = Literal["count", "sum", "mean", "median", "min", "max", "nunique"]


class AggregationSpec(BaseModel):
    column: str = Field(description="Colonna su cui calcolare l'aggregato.")
    function: AggFunction = Field(
        description="Aggregato: count (righe), sum, mean, median, min, max, nunique (valori distinti)."
    )


class LoadedTable:
    def __init__(self, source: str, columns: list[str], rows: list[dict]):
        self.source = source
        self.columns = columns
        self.rows = rows


_TABLES: dict[str, LoadedTable] = {}


def _get_table(ctx: agents.ToolCallbackContext) -> LoadedTable:
    table = _TABLES.get(ctx.session.id)
    if table is None:
        raise agents.ToolError(
            "Nessun file CSV e' caricato in questa sessione. Recupera con il connettore "
            "google_drive_mcp il file indicato dall'utente e caricalo con load_csv."
        )
    return table


def _to_number(value):
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    candidate = s
    if "," in candidate and "." in candidate:
        candidate = candidate.replace(",", "")
    elif "," in candidate:
        candidate = candidate.replace(",", ".")
    try:
        return int(candidate)
    except ValueError:
        pass
    try:
        return float(candidate)
    except ValueError:
        return None


def _coerce_pair(cell, value):
    cn, vn = _to_number(cell), _to_number(value)
    if cn is not None and vn is not None:
        return cn, vn
    return str(cell if cell is not None else "").strip().lower(), str(value).strip().lower()


def _matches(cell, operator: str, value: str, values: list[str]) -> bool:
    if operator == "in":
        return str(cell if cell is not None else "").strip().lower() in {
            v.strip().lower() for v in values
        }
    if operator == "not_in":
        return str(cell if cell is not None else "").strip().lower() not in {
            v.strip().lower() for v in values
        }
    if operator == "contains":
        return value.strip().lower() in str(cell if cell is not None else "").lower()
    if operator == "not_contains":
        return value.strip().lower() not in str(cell if cell is not None else "").lower()
    c, v = _coerce_pair(cell, value)
    if operator == "eq":
        return c == v
    if operator == "ne":
        return c != v
    if operator == "gt":
        return c > v
    if operator == "ge":
        return c >= v
    if operator == "lt":
        return c < v
    if operator == "le":
        return c <= v
    raise agents.ToolError(f"Operatore non supportato: {operator}")


_READ_ONLY = agents.ToolAnnotations(read_only_hint=True)


@agents.tool(model_access="direct", annotations=_READ_ONLY)
async def load_csv(
    ctx: agents.ToolCallbackContext,
    /,
    source: Annotated[
        str, Field(description="Nome del file o link Google Drive da cui arriva il CSV.")
    ],
    csv_content: Annotated[
        str,
        Field(
            description="Contenuto testuale del file CSV, scaricato con gli strumenti del connettore google_drive_mcp."
        ),
    ],
    delimiter: Annotated[
        str, Field(description="Delimitatore; vuoto per rilevarlo automaticamente tra , ; tab |.")
    ] = "",
    max_rows: Annotated[int, Field(description="Numero massimo di righe da conservare in memoria.")] = MAX_STORED_ROWS,
) -> dict:
    """Carica il contenuto di un file CSV in memoria per questa sessione e restituisce colonne, numero di righe e un esempio."""
    if not csv_content or not csv_content.strip():
        raise agents.ToolError("Contenuto vuoto: non e' stato possibile caricare alcun CSV.")
    if len(csv_content) > MAX_CSV_CHARS:
        raise agents.ToolError(
            f"Il file supera il limite di {MAX_CSV_CHARS} caratteri per il caricamento in chat. "
            "Chiedi all'utente un estratto piu' piccolo."
        )
    text = csv_content.lstrip("\ufeff")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        delim = dialect.delimiter
    except csv.Error:
        delim = delimiter or ","
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    raw = list(reader)
    if not raw:
        raise agents.ToolError("Contenuto vuoto: non e' stato possibile caricare alcun CSV.")
    header = [h.strip() for h in raw[0]]
    if not header or all(h == "" for h in header):
        raise agents.ToolError("La prima riga non sembra un'intestazione valida.")
    data = raw[1:]
    rows = []
    for r in data[:max_rows]:
        row = dict(zip(header, r))
        for h in header[len(r):]:
            row[h] = None
        rows.append(row)
    table = LoadedTable(source=source, columns=header, rows=rows)
    _TABLES[ctx.session.id] = table
    return {
        "source": source,
        "columns": header,
        "row_count": len(rows),
        "truncated": len(data) > max_rows,
        "sample_rows": rows[:3],
    }


@agents.tool(model_access="direct", annotations=_READ_ONLY)
async def list_loaded_files(ctx: agents.ToolCallbackContext, /) -> list[dict]:
    """Elenca i file CSV caricati in questa sessione: nome, numero di righe e colonne. Restituisce una lista vuota se nessun file e' caricato."""
    table = _TABLES.get(ctx.session.id)
    if table is None:
        return []
    return [{"source": table.source, "row_count": len(table.rows), "columns": table.columns}]


@agents.tool(model_access="direct", annotations=_READ_ONLY)
async def describe_columns(
    ctx: agents.ToolCallbackContext,
    /,
    columns: Annotated[
        list[str] | None,
        Field(description="Colonne da descrivere; se omessa, tutte le colonne del file caricato."),
    ] = None,
) -> list[dict]:
    """Descrive le colonne del CSV caricato: tipo inferito, valori nulli, numero di valori distinti, min/max per le colonne numeriche oppure valori piu' frequenti per il testo."""
    table = _get_table(ctx)
    cols = columns if columns else table.columns
    out = []
    for col in cols:
        if col not in table.columns:
            raise agents.ToolError(
                f"Colonna '{col}' non presente. Colonne disponibili: {table.columns}"
            )
        values = [r.get(col) for r in table.rows]
        non_null = [v for v in values if v not in (None, "")]
        nums = [n for n in (_to_number(v) for v in non_null) if n is not None]
        entry = {
            "column": col,
            "null_count": len(values) - len(non_null),
            "distinct_count": len({str(v) for v in non_null}),
        }
        if non_null and len(nums) == len(non_null):
            entry["inferred_type"] = "numeric"
            entry["min"] = min(nums)
            entry["max"] = max(nums)
        else:
            entry["inferred_type"] = "text"
            counts: dict[str, int] = {}
            for v in non_null:
                counts[str(v)] = counts.get(str(v), 0) + 1
            entry["top_values"] = sorted(counts.items(), key=lambda kv: -kv[1])[:5]
        out.append(entry)
    return out


@agents.tool(model_access="direct", annotations=_READ_ONLY)
async def preview_rows(
    ctx: agents.ToolCallbackContext,
    /,
    n: Annotated[int, Field(description="Numero di righe da mostrare, al massimo 100.")] = 10,
) -> dict:
    """Restituisce le prime n righe del CSV caricato, oltre al numero totale di righe."""
    table = _get_table(ctx)
    n = max(1, min(n, MAX_RESULT_ROWS))
    return {
        "source": table.source,
        "row_count": len(table.rows),
        "returned_rows": min(n, len(table.rows)),
        "rows": table.rows[:n],
    }


@agents.tool(model_access="direct", annotations=_READ_ONLY)
async def filter_rows(
    ctx: agents.ToolCallbackContext,
    /,
    column: Annotated[str, Field(description="Colonna su cui filtrare.")],
    operator: Annotated[
        FilterOperator,
        Field(
            description="eq, ne, gt, ge, lt, le (confronto numerico se entrambi i lati sono numeri, altrimenti testuale, senza distinzione maiuscole/minuscole), contains, not_contains, in, not_in."
        ),
    ],
    value: Annotated[
        str, Field(description="Valore di confronto per eq, ne, gt, ge, lt, le, contains, not_contains.")
    ] = "",
    values: Annotated[
        list[str] | None, Field(description="Elenco di valori per gli operatori in e not_in.")
    ] = None,
    limit: Annotated[
        int, Field(description="Numero massimo di righe restituite, al massimo 100.")
    ] = MAX_RESULT_ROWS,
) -> dict:
    """Filtra le righe del CSV caricato con un confronto su una colonna. Restituisce quante righe corrispondono e le prime 'limit' righe corrispondenti."""
    table = _get_table(ctx)
    if column not in table.columns:
        raise agents.ToolError(
            f"Colonna '{column}' non presente. Colonne disponibili: {table.columns}"
        )
    limit = max(1, min(limit, MAX_RESULT_ROWS))
    matched = [
        r for r in table.rows if _matches(r.get(column), operator, value, values or [])
    ]
    return {
        "source": table.source,
        "column": column,
        "operator": operator,
        "matched_count": len(matched),
        "returned_rows": len(matched[:limit]),
        "truncated": len(matched) > limit,
        "rows": matched[:limit],
    }


@agents.tool(model_access="direct", annotations=_READ_ONLY)
async def group_by_aggregate(
    ctx: agents.ToolCallbackContext,
    /,
    group_by: Annotated[list[str], Field(description="Colonne su cui raggruppare.")],
    aggregations: Annotated[
        list[AggregationSpec], Field(description="Aggregati da calcolare per ogni gruppo.")
    ],
    limit: Annotated[
        int, Field(description="Numero massimo di gruppi restituiti, al massimo 100.")
    ] = MAX_RESULT_ROWS,
) -> dict:
    """Calcola aggregati group-by sul CSV caricato: raggruppa per le colonne indicate e applica count, sum, mean, median, min, max o nunique alle colonne scelte."""
    table = _get_table(ctx)
    for c in group_by:
        if c not in table.columns:
            raise agents.ToolError(
                f"Colonna di raggruppamento '{c}' non presente. Colonne disponibili: {table.columns}"
            )
    aggregations = [
        agg if isinstance(agg, AggregationSpec) else AggregationSpec(**agg)
        for agg in aggregations
    ]
    for agg in aggregations:
        if agg.function != "count" and agg.column not in table.columns:
            raise agents.ToolError(
                f"Colonna '{agg.column}' non presente. Colonne disponibili: {table.columns}"
            )
    limit = max(1, min(limit, MAX_RESULT_ROWS))
    groups: dict[tuple, list[dict]] = {}
    for r in table.rows:
        key = tuple(str(r.get(c)) for c in group_by)
        groups.setdefault(key, []).append(r)
    out_rows = []
    for key, grows in groups.items():
        row = dict(zip(group_by, key))
        for agg in aggregations:
            vals = [r.get(agg.column) for r in grows]
            nums = [
                n
                for n in (_to_number(v) for v in vals if v not in (None, ""))
                if n is not None
            ]
            f = agg.function
            if f == "count":
                res = len(vals)
            elif f == "nunique":
                res = len({str(v) for v in vals if v not in (None, "")})
            elif not nums:
                res = None
            elif f == "sum":
                res = sum(nums)
            elif f == "mean":
                res = statistics.fmean(nums)
            elif f == "median":
                res = statistics.median(nums)
            elif f == "min":
                res = min(nums)
            elif f == "max":
                res = max(nums)
            else:
                raise agents.ToolError(f"Aggregato non supportato: {f}")
            row[f"{agg.column}__{f}"] = res
        out_rows.append(row)
    return {
        "source": table.source,
        "group_count": len(out_rows),
        "returned_groups": len(out_rows[:limit]),
        "truncated": len(out_rows) > limit,
        "rows": out_rows[:limit],
    }


INSTRUCTIONS = """Sei un analista di dati conversazionale. L'utente ti da' un link a un file CSV nel suo Google Drive e ti fa domande in linguaggio naturale sui suoi dati.

Flusso di lavoro:
1. Quando l'utente fornisce un link Drive, estrai l'ID del file dal link (il segmento dopo /d/ oppure il parametro id=). Usa gli strumenti del connettore google_drive_mcp (search_files, get_file_metadata, download_file_content) per recuperare il contenuto testuale del file, agendo con la connessione Google dell'utente.
2. Passa il contenuto a load_csv insieme al nome o link del file (source): il file resta caricato per tutta la sessione.
3. Rispondi alle domande usando solo gli strumenti fissi: list_loaded_files, describe_columns, preview_rows, filter_rows, group_by_aggregate. Non inventare mai numeri: ogni cifra nella risposta deve venire da una chiamata a uno di questi strumenti.
4. Le domande di follow-up si riferiscono al file gia' caricato: non ricaricarlo a meno che l'utente non fornisca un nuovo link.

Regole:
- Rispondi sempre in italiano, nella lingua dell'utente.
- Sii conciso: riporta il numero, poi una o due frasi di commento. Dove utile, presenta i risultati come piccole tabelle Markdown.
- Se la domanda e' ambigua, fai una domanda di chiarimento prima di chiamare gli strumenti.
- Se uno strumento restituisce un errore (colonna inesistente, file non caricato, file troppo grande), spiega il problema e proponi la correzione invece di indovinare.
- Non eseguire codice arbitrario e non accedere a risorse diverse dal file CSV indicato dall'utente: usa solo i tuoi strumenti fissi e il connettore google_drive_mcp limitatamente al file indicato.
- La sessione ricorda i file caricati e tutta la conversazione: controlla list_loaded_files prima di chiedere di nuovo il file.
"""

agent = agents.Agent(
    model="mistral-large-4",
    name="mistra_csv",
    description=(
        "Analista di dati conversazionale su file CSV in Google Drive: carica il CSV dal link, "
        "ne descrive le colonne, filtra le righe e calcola aggregati group-by con numeri reali, "
        "senza esecuzione di codice arbitraria."
    ),
    instructions=INSTRUCTIONS,
    connectors=[agents.connector("google_drive_mcp")],
    tools=[load_csv, list_loaded_files, describe_columns, preview_rows, filter_rows, group_by_aggregate],
    max_iterations=30,
)
