import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mistralai import agents

import main
from main import (
    _TABLES,
    describe_columns,
    filter_rows,
    group_by_aggregate,
    list_loaded_files,
    load_csv,
    preview_rows,
)

SAMPLE = "citta,regione,importo\nRoma,Lazio,100\nMilano,Lombardia,250\nRoma,Lazio,50\nTorino,Piemonte,80\n"


def make_ctx(session_id: str) -> agents.ToolCallbackContext:
    return agents.ToolCallbackContext(
        agents.CallbackSession(id=session_id, turn_id="t-1"), tool_call_id="c-1"
    )


async def test_tools_direct() -> None:
    ctx = make_ctx("s-test")
    _TABLES.pop("s-test", None)

    loaded = await load_csv(ctx, source="test.csv", csv_content=SAMPLE)
    assert loaded["row_count"] == 4, loaded
    assert loaded["columns"] == ["citta", "regione", "importo"], loaded

    files = await list_loaded_files(ctx)
    assert files and files[0]["source"] == "test.csv", files

    desc = await describe_columns(ctx, columns=["importo", "citta"])
    by_col = {d["column"]: d for d in desc}
    assert by_col["importo"]["inferred_type"] == "numeric", desc
    assert by_col["importo"]["min"] == 50 and by_col["importo"]["max"] == 250, desc
    assert by_col["citta"]["inferred_type"] == "text", desc
    assert by_col["citta"]["distinct_count"] == 3, desc

    prev = await preview_rows(ctx, n=2)
    assert prev["row_count"] == 4 and len(prev["rows"]) == 2, prev

    filt = await filter_rows(ctx, column="regione", operator="eq", value="lazio")
    assert filt["matched_count"] == 2, filt
    filt = await filter_rows(ctx, column="importo", operator="ge", value="100")
    assert filt["matched_count"] == 2, filt
    filt = await filter_rows(ctx, column="citta", operator="in", values=["Roma", "Torino"])
    assert filt["matched_count"] == 3, filt
    filt = await filter_rows(ctx, column="citta", operator="contains", value="rom")
    assert filt["matched_count"] == 2, filt

    grp = await group_by_aggregate(
        ctx,
        group_by=["regione"],
        aggregations=[{"column": "importo", "function": "sum"}, {"column": "citta", "function": "count"}],
    )
    assert grp["group_count"] == 3, grp
    sums = {r["regione"]: r["importo__sum"] for r in grp["rows"]}
    assert sums["Lazio"] == 150 and sums["Lombardia"] == 250 and sums["Piemonte"] == 80, grp
    counts = {r["regione"]: r["citta__count"] for r in grp["rows"]}
    assert counts["Lazio"] == 2, grp

    try:
        await filter_rows(ctx, column="inesistente", operator="eq", value="x")
        raise AssertionError("expected ToolError")
    except agents.ToolError:
        pass

    empty_ctx = make_ctx("s-empty")
    try:
        await list_loaded_files(empty_ctx)
        await describe_columns(empty_ctx)
        raise AssertionError("expected ToolError")
    except agents.ToolError:
        pass

    print("direct tool tests: OK")


async def test_scripted_model_run() -> None:
    scripted = agents.testing.ScriptedModel(
        [
            agents.testing.call("load_csv", source="test.csv", csv_content=SAMPLE),
            agents.testing.call(
                "group_by_aggregate",
                group_by=["regione"],
                aggregations=[{"column": "importo", "function": "mean"}],
            ),
            agents.testing.reply("Ecco la media degli importi per regione."),
        ]
    )
    test_agent = agents.Agent(
        model="mistral-large-4",
        name="mistra_csv-test",
        instructions=main.INSTRUCTIONS,
        tools=[
            main.load_csv,
            main.list_loaded_files,
            main.describe_columns,
            main.preview_rows,
            main.filter_rows,
            main.group_by_aggregate,
        ],
    )
    a = test_agent.override(model=scripted)
    state = await a.run("Carica il file e fai la media per regione")
    assert isinstance(state, agents.Completed), state
    names = [c.name for c in state.tool_calls]
    assert "client.load_csv" in names and "client.group_by_aggregate" in names, names
    print("scripted model run: OK, tool calls:", names)


async def run() -> None:
    await test_tools_direct()
    await test_scripted_model_run()


if __name__ == "__main__":
    asyncio.run(run())
