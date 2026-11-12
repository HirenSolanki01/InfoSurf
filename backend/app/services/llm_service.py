import logging
from typing import Any
from urllib.parse import urlsplit

import requests

from app.config import settings

logger = logging.getLogger(__name__)


def get_validated_ollama_base_url() -> str:
    """Return server-configured OLLAMA_BASE_URL after enforcing host allowlist in production."""
    raw = settings.OLLAMA_BASE_URL.strip().rstrip("/")
    parsed = urlsplit(raw)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not host:
        raise ValueError("Invalid OLLAMA_BASE_URL configuration.")
    if settings.ENVIRONMENT == "production":
        allowed = {h.lower() for h in settings.ALLOWED_OLLAMA_HOSTS}
        if "*" in allowed or host not in allowed:
            raise ValueError("Configured OLLAMA_BASE_URL host is not allowlisted for production.")
    return raw

def clean_query_keywords(query: str) -> list[str]:
    # Extract keywords for local smart search
    stop_words = {
        'the', 'a', 'an', 'and', 'or', 'but', 'is', 'are', 'was', 'were', 
        'be', 'been', 'being', 'in', 'on', 'at', 'to', 'for', 'with', 'by', 
        'about', 'against', 'between', 'into', 'through', 'during', 'before', 
        'after', 'above', 'below', 'from', 'up', 'down', 'out', 'off', 
        'over', 'under', 'again', 'further', 'then', 'once', 'here', 'there', 
        'when', 'where', 'why', 'how', 'all', 'any', 'both', 'each', 'few', 
        'more', 'most', 'other', 'some', 'such', 'no', 'nor', 'not', 'only', 
        'own', 'same', 'so', 'than', 'too', 'very', 's', 't', 'can', 'will', 
        'just', 'don', 'should', 'now', 'what', 'who', 'which', 'this', 'that'
    }
    words = [w.lower().strip("?,.!:;\"'") for w in query.split()]
    return [w for w in words if w and w not in stop_words]

def run_local_mock_llm(query: str, context_chunks: list[dict[str, Any]]) -> str:
    """
    Offline/local semantic text synthesizer that parses sentences in context chunks
    to match keywords in the query. Returns a synthesized, cited answer.
    """
    if not context_chunks:
        return "I cannot find the answer in the provided documents because there are no files in the workspace yet. Please upload a PDF, add a Web URL, YouTube link, or GitHub repo first!"
        
    keywords = clean_query_keywords(query)
    
    # Map from doc_id to its index in citation list (1-indexed)
    doc_citation_map = {}
    citation_index = 1
    citations_list = []
    
    for chunk in context_chunks:
        doc_id = chunk["doc_id"]
        if doc_id not in doc_citation_map:
            doc_citation_map[doc_id] = {
                "num": citation_index,
                "name": chunk["doc_name"],
                "type": chunk["source_type"],
                "url": chunk["source_url"]
            }
            citations_list.append(doc_citation_map[doc_id])
            citation_index += 1
            
    # Try to find matching sentences in the chunks
    matched_sentences = []
    
    for chunk in context_chunks:
        text = chunk["text"]
        doc_num = doc_citation_map[chunk["doc_id"]]["num"]
        
        # Split text into sentences (crude split)
        sentences = [s.strip() for s in text.replace("?", ".").replace("!", ".").split(".") if s.strip()]
        
        for sentence in sentences:
            # Score sentence based on keyword match
            score = 0
            sentence_lower = sentence.lower()
            for kw in keywords:
                if kw and kw in sentence_lower:
                    score += 1
                    
            if score > 0:
                matched_sentences.append({
                    "text": sentence,
                    "score": score,
                    "doc_num": doc_num,
                    "doc_name": chunk["doc_name"]
                })
                
    # Sort matched sentences by score
    matched_sentences.sort(key=lambda x: x["score"], reverse=True)
    
    if matched_sentences:
        # Take top 4 unique matched sentences to build a coherent response
        seen_sentences = set()
        chosen = []
        for s in matched_sentences:
            if len(chosen) >= 4:
                break
            # Avoid duplicate matching sentences
            cleaned = s["text"].lower()
            if cleaned not in seen_sentences:
                seen_sentences.add(cleaned)
                chosen.append(s)
                
        # Group sentences by document to make it readable
        response_parts = ["Based on the details found in your workspace:"]
        
        # Grouping
        grouped = {}
        for item in chosen:
            doc_num = item["doc_num"]
            if doc_num not in grouped:
                grouped[doc_num] = []
            grouped[doc_num].append(item["text"])
            
        for doc_num, s_list in grouped.items():
            doc_meta = next(c for c in citations_list if c["num"] == doc_num)
            joined_sentences = ". ".join(s_list) + "."
            response_parts.append(f"- From **{doc_meta['name']}** ({doc_meta['type']}): \"{joined_sentences}\" [{doc_num}]")
            
        return "\n\n".join(response_parts)
    else:
        # Fallback summary: synthesize a generic answer from the first two chunks
        response_parts = ["Here is what I found in the retrieved documents:"]
        for idx in range(min(2, len(context_chunks))):
            chunk = context_chunks[idx]
            doc_num = doc_citation_map[chunk["doc_id"]]["num"]
            # Take the first 150 characters
            snippet = chunk["text"][:180].strip() + "..."
            response_parts.append(f"- **{chunk['doc_name']}**: \"{snippet}\" [{doc_num}]")
        
        response_parts.append("\nIf you need specific details, please ask a question targeting keywords in the documents.")
        return "\n\n".join(response_parts)

def resolve_provider_and_model(
    provider: str | None = None,
    model: str | None = None,
) -> tuple[str, str]:
    """Validate requested provider/model against the server-side allowlist."""
    allowed = settings.get_allowed_models()
    selected_provider = (provider or settings.LLM_PROVIDER).strip().lower()
    if selected_provider not in allowed:
        raise ValueError(f"Unsupported LLM provider: {selected_provider}")

    allowed_models = allowed[selected_provider]
    if model is not None:
        selected_model = model.strip()
        if selected_model not in allowed_models:
            raise ValueError(f"Model '{selected_model}' is not allowlisted for {selected_provider}.")
    else:
        if selected_provider == "ollama":
            selected_model = settings.OLLAMA_MODEL
        else:
            selected_model = allowed_models[0]

    return selected_provider, selected_model


def generate_answer(
    query: str,
    context_chunks: list[dict[str, Any]],
    provider: str | None = None,
    model: str | None = None,
    has_documents: bool = False,
) -> dict[str, Any]:
    """
    Orchestrates response generation using the selected server-allowlisted provider.
    Returns a dict with 'content' (answer text) and 'citations' (list of cited documents).
    """
    selected_provider, selected_model = resolve_provider_and_model(provider, model)

    # 1. Setup citations list mapping
    citations = []
    doc_id_to_citation_index = {}
    citation_counter = 1

    for chunk in context_chunks:
        doc_id = chunk["doc_id"]
        if doc_id not in doc_id_to_citation_index:
            doc_id_to_citation_index[doc_id] = citation_counter
            citations.append({
                "index": citation_counter,
                "doc_id": doc_id,
                "name": chunk["doc_name"],
                "source_type": chunk["source_type"],
                "source_url": chunk["source_url"],
            })
            citation_counter += 1

    # If no contexts meet the relevance threshold, return a clear source-grounded response
    if not context_chunks:
        if has_documents:
            empty_msg = "I could not find relevant information in your sources for that question."
        else:
            empty_msg = "I cannot find any documents in this workspace to answer your query. Please upload files or add links first."
        return {
            "content": empty_msg,
            "citations": [],
        }

    # 2. Construct LLM system & context prompt
    context_str = ""
    for chunk in context_chunks:
        idx = doc_id_to_citation_index[chunk["doc_id"]]
        context_str += f"Source [{idx}] ({chunk['doc_name']}):\n{chunk['text']}\n---\n\n"

    prompt = (
        "You are InfoSurf, an AI-powered Enterprise Knowledge Hub. Answer the user's question based strictly on the provided sources.\n"
        "Instructions:\n"
        "- Do not make up facts or use external knowledge. If the source material is insufficient, explain what is missing.\n"
        "- You must cite your source using standard square bracket notations, like [1] or [2], matching the index from the provided source list.\n"
        "- Insert citation brackets at the end of sentences that use information from that source.\n\n"
        "Provided Sources:\n"
        f"{context_str}"
        "User Question:\n"
        f"{query}\n\n"
        "Answer (be helpful, structured, and clear):"
    )

    content_answer = ""

    try:
        if selected_provider == "ollama":
            url = f"{get_validated_ollama_base_url()}/api/chat"
            payload = {
                "model": selected_model,
                "messages": [{"role": "user", "content": prompt}],
                "stream": False,
            }
            res = requests.post(url, json=payload, timeout=25)
            if res.status_code == 200:
                content_answer = res.json()["message"]["content"]
            else:
                raise ValueError(f"Ollama server returned status code {res.status_code}")

        elif selected_provider == "gemini":
            key = settings.GEMINI_API_KEY.get_secret_value() if settings.GEMINI_API_KEY else None
            if not key:
                raise ValueError("Gemini API key is not configured on the server.")
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{selected_model}:generateContent"
            headers = {"x-goog-api-key": key}
            payload = {
                "contents": [{"parts": [{"text": prompt}]}]
            }
            res = requests.post(url, headers=headers, json=payload, timeout=25)
            if res.status_code == 200:
                res_data = res.json()
                content_answer = res_data["candidates"][0]["content"]["parts"][0]["text"]
            else:
                raise ValueError(f"Gemini API returned status code {res.status_code}")

        elif selected_provider == "openai":
            key = settings.OPENAI_API_KEY.get_secret_value() if settings.OPENAI_API_KEY else None
            if not key:
                raise ValueError("OpenAI API key is not configured on the server.")
            url = "https://api.openai.com/v1/chat/completions"
            headers = {"Authorization": f"Bearer {key}"}
            payload = {
                "model": selected_model,
                "messages": [{"role": "user", "content": prompt}],
            }
            res = requests.post(url, headers=headers, json=payload, timeout=25)
            if res.status_code == 200:
                content_answer = res.json()["choices"][0]["message"]["content"]
            else:
                raise ValueError(f"OpenAI API returned status code {res.status_code}")

        else:
            content_answer = run_local_mock_llm(query, context_chunks)

    except Exception:
        # Log full exception server-side only; never leak exception details or keys to clients.
        logger.exception("Error in LLM generation for provider=%s", selected_provider)
        content_answer = (
            "*[Selected LLM provider is currently unavailable. Falling back to offline matcher.]*\n\n"
            + run_local_mock_llm(query, context_chunks)
        )

    return {
        "content": content_answer,
        "citations": citations,
    }
