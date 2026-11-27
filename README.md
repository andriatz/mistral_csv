# mistra_csv

Agente analista di dati conversazionale costruito con il [Mistral Agents SDK](https://docs.mistral.ai/studio/agents/getting-started/quickstart) (`mistralai-agents`, `from mistralai import agents`).

L'utente fornisce un link a un file CSV in Google Drive e fa domande in linguaggio naturale. L'agente usa il connettore `google_drive_mcp` (con la connessione Google dell'utente che avvia la sessione) per scaricare il file, poi risponde usando **solo strumenti fissi**, senza esecuzione di codice arbitraria (nessuna sandbox: niente shell, file o rete accessibili al codice del modello):

| Tool | Cosa fa |
| --- | --- |
| `load_csv` | Carica il contenuto CSV in memoria per la sessione e restituisce colonne, numero di righe ed esempio |
| `list_loaded_files` | Elenca i file caricati nella sessione (memoria della conversazione) |
| `describe_columns` | Tipo inferito, nulli, distinct, min/max o valori piu' frequenti per colonna |
| `preview_rows` | Prime n righe del file caricato |
| `filter_rows` | Filtro su una colonna: eq, ne, gt, ge, lt, le, contains, not_contains, in, not_in |
| `group_by_aggregate` | Aggregati group-by: count, sum, mean, median, min, max, nunique |

## Memoria

Le sessioni dell'agente deployato sono durature e memorizzate da Mistral: nella stessa conversazione l'agente ricorda il file caricato e tutto cio' che e' stato discusso, quindi le domande di follow-up non richiedono di rispiegare nulla.

## Sviluppo locale

```bash
uv sync
uv run agents info        # verifica che il CLI carichi l'agente da main.py
uv run python tests/test_agent.py   # test senza API key (ScriptedModel + test diretti dei tool)
uv run agents chat        # chat locale (serve MISTRAL_API_KEY in .env)
```

## Deploy su Mistral Cloud (managed)

Il progetto viene buildato da Mistral a partire dal commit pushato sul repository GitHub (connettore GitHub collegato in Studio). Dal pannello Mistral MCP:

- `deploy_workflow_deployment` con `github_url`, `revision`, `build_directory` (la cartella del progetto), `hardened=true` (obbligatorio: il connettore google_drive_mcp agisce on-behalf-of dell'utente della sessione)
- poi `wait_workflow_deployment_ready` con il `requested_revision`

## Come chattare con l'agente da Vibe

Dopo il deploy, l'agente e' raggiungibile in Vibe (Le Chat / Vibe web) all'URL:

```
https://chat.mistral.ai/managed-agents/mistra_csv
```

Ogni conversazione e' una sessione dell'agente: basta incollare il link del CSV e fare la prima domanda, poi continuare con le domande di follow-up nella stessa chat. Le sessioni sono elencate anche in Mistral Studio > Managed Agents > Agent sessions (`https://console.mistral.ai/build/managed-agents/sessions`), dove si vedono messaggi e tool call. In alternativa, da terminale: `uv run agents chat mistra_csv`, oppure via Session API con `agents.Agent.load_from(agent_name="mistra_csv")`.

## Limiti noti

- Il contenuto del CSV passa per la chat come testo: limite di ~5 MB per file (`MAX_CSV_CHARS` in `main.py`); file piu' grandi vanno ridotti a un estratto.
- I dati caricati vivent nella memoria del worker per sessione: se il worker viene riavviato, lo strumento segnala "nessun file caricato" e il modello ricarica il file dallo storico della conversazione.
- I risultati di `filter_rows` e `group_by_aggregate` sono limitati a 100 righe/gruppi restituiti (il conteggio totale e' sempre reported).
