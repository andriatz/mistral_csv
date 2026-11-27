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

## Registrazione dell'agente e chat da Vibe (passo necessario)

La pagina di Vibe/Le Chat `https://chat.mistral.ai/managed-agents/<nome>` e la lista agenti in Studio (`console.mistral.ai/build/managed-agents`) leggono il registro agenti (`/v2/agents`), che viene popolato da `agents deploy` / `agents serve` (registrano l'agente e ricevono dal control plane il `chat_url` ufficiale). Un deploy fatto solo via MCP `deploy_workflow_deployment` crea deployment + worker ma non la voce nel registro: per questo il link nuda da 404. Per registrare l'agente basta eseguire una volta, dal PC, dal clone del repo:

```bash
git clone https://github.com/andriatz/mistral_csv.git && cd mistral_csv
uv sync
printf 'MISTRAL_API_KEY=<chiave-studio-con-accesso-Workflows>\n' > .env   # .env e' in .gitignore
uv run --env-file .env agents deploy
```

`agents deploy` stampa `Try the agent: • in Vibe Code Web: https://chat.mistral.ai/managed-agents/...` (con `?source=agents_api&shareContext=...`): quello e' il link corretto da cliccare. Da quel momento l'agente appare in Studio > Managed Agents e ogni chat in Vibe e' una sessione duratura dell'agente: incolli il link del CSV, fai la prima domanda e continui con i follow-up nella stessa conversazione.

Sessioni e trace: Mistral Studio > Managed Agents > Agent sessions (`https://console.mistral.ai/build/managed-agents/sessions`).

Alternative sempre valide: da terminale `uv run --env-file .env agents chat mistra_csv`, oppure via Session API con `agents.Agent.load_from(agent_name="mistra_csv")`.

## Limiti noti

- Il contenuto del CSV passa per la chat come testo: limite di ~5 MB per file (`MAX_CSV_CHARS` in `main.py`); file piu' grandi vanno ridotti a un estratto.
- I dati caricati vivent nella memoria del worker per sessione: se il worker viene riavviato, lo strumento segnala "nessun file caricato" e il modello ricarica il file dallo storico della conversazione.
- I risultati di `filter_rows` e `group_by_aggregate` sono limitati a 100 righe/gruppi restituiti (il conteggio totale e' sempre reported).
