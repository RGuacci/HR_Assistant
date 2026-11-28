import chainlit as cl
import ollama
import chromadb
import os
import uuid

from dotenv import load_dotenv
from chromadb.utils import embedding_functions


# Fase 1: lettura e suddivisione dei CV

documents_dir = "resumes"

documents = []
metadatas = []
ids = []

for filename in os.listdir(documents_dir):
    if filename.endswith(".txt"):
        file_path = os.path.join(documents_dir, filename)

        with open(file_path, "r", encoding="utf-8") as file:
            testo = file.read().replace("\n", ".")
            chunks = testo.split("### ")

            for chunk in chunks:
                if chunk.strip():
                    documents.append(chunk)
                    metadatas.append({"source": filename})
                    ids.append(str(uuid.uuid4()))

print(documents, metadatas, ids)


# Fase 2: creazione della collection Chroma

load_dotenv()

openai_key = os.getenv("OPENAI_API_KEY")

openai_ef = embedding_functions.OpenAIEmbeddingFunction(
    api_key=openai_key,
    model_name="text-embedding-3-small"
)

chroma_client = chromadb.Client()

collection = chroma_client.get_or_create_collection(
    name="CVs",
    embedding_function=openai_ef
)

collection.add(
    documents=documents,
    metadatas=metadatas,
    ids=ids
)


# Fase 3: chatbot Chainlit

@cl.on_chat_start
def on_chat_start():
    cl.user_session.set(
        "messages",
        [
            {
                "role": "system",
                "content": (
                    "Sei un assistente specializzato nel mondo HR. "
                    "Rispondi in modo professionale e sintetico. "
                    "Il tuo ruolo è individuare il candidato ideale "
                    "rispetto alle richieste dell'utente."
                )
            }
        ]
    )


@cl.on_message
async def handle_message(message: cl.Message):
    user_question = message.content

    results = collection.query(
        query_texts=[user_question],
        n_results=1
    )

    # Se la ricerca non restituisce documenti, non possiamo proseguire.
    if not results["documents"] or not results["documents"][0]:
        await cl.Message(
            content="Non ho trovato una corrispondenza."
        ).send()
        return

    source = results["metadatas"][0][0]["source"]
    relevant_chunk = results["documents"][0][0]

    def first_100_lines(file_path):
        with open(file_path, "r", encoding="utf-8") as file:
            lines = []

            for i, line in enumerate(file):
                if i >= 100:
                    break

                lines.append(line.strip())

        return "\n".join(lines)

    candidate_path = os.path.join(documents_dir, source)
    candidate_text = first_100_lines(candidate_path)

    # Chiediamo a Ollama di estrarre il nome dal CV.
    name_response = ollama.chat(
        model="qwen3:8b",
        messages=[
            {
                "role": "system",
                "content": (
                    "Dato il testo di un CV, individua solo nome e cognome "
                    "del candidato. Se non sono presenti, scrivi "
                    "'Nome non trovato'."
                )
            },
            {
                "role": "user",
                "content": candidate_text
            }
        ]
    )

    candidate_name = name_response["message"]["content"]

    context = (
        f"Nome file: {source}\n"
        f"Nome candidato: {candidate_name}\n"
        f"Paragrafo rilevante: {relevant_chunk}"
    )

    prompt = f"""
Dato il seguente contesto:
[[[{context}]]]

Rispondi alla domanda dell'utente:
[[[{user_question}]]]

Indica il nome del file e il nome del candidato.
Argomenta la scelta usando il contenuto del paragrafo.
Se non trovi una corrispondenza, rispondi:
"Non ho trovato una corrispondenza".
"""

    messages = cl.user_session.get("messages", [])
    messages.append({"role": "user", "content": prompt})

    response = cl.Message(content="")
    await response.send()

    try:
        stream = ollama.chat(
            model="qwen3:8b",
            messages=messages,
            stream=True
        )

        for token in stream:
            await response.stream_token(token["message"]["content"])

        messages.append({
            "role": "assistant",
            "content": response.content
        })

        await response.update()

    except Exception as e:
        error_message = f"Si è verificato un errore: {str(e)}"
        await cl.Message(content=error_message).send()
        print(error_message)

    cl.user_session.set("messages", messages)