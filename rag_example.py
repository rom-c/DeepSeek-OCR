"""
DeepSeek-OCR RAG System Example
A complete example showing how to build a RAG system with DeepSeek-OCR
"""

import os
from pathlib import Path
from typing import List, Dict
import json

# ============================================================================
# STEP 1: Document Ingestion with DeepSeek-OCR
# ============================================================================

class DeepSeekOCRIngestion:
    """Handle document ingestion using DeepSeek-OCR"""

    def __init__(self, model_path='deepseek-ai/DeepSeek-OCR'):
        """Initialize DeepSeek-OCR model"""
        from transformers import AutoModel, AutoTokenizer
        import torch

        self.tokenizer = AutoTokenizer.from_pretrained(model_path, trust_remote_code=True)
        self.model = AutoModel.from_pretrained(
            model_path,
            _attn_implementation='flash_attention_2',
            trust_remote_code=True,
            use_safetensors=True
        )
        self.model = self.model.eval().cuda().to(torch.bfloat16)

    def process_document(self, image_path: str, output_dir: str) -> Dict:
        """
        Process a document and extract structured content

        Args:
            image_path: Path to document image/PDF
            output_dir: Directory to save outputs

        Returns:
            Dictionary with extracted text and metadata
        """
        prompt = "<image>\n<|grounding|>Convert the document to markdown."

        # Process with DeepSeek-OCR
        result = self.model.infer(
            self.tokenizer,
            prompt=prompt,
            image_file=image_path,
            output_path=output_dir,
            base_size=1024,
            image_size=640,
            crop_mode=True,
            save_results=True,
            test_compress=True
        )

        return {
            'source': image_path,
            'text': result,
            'output_dir': output_dir
        }

    def batch_process(self, document_paths: List[str], output_base_dir: str) -> List[Dict]:
        """Process multiple documents in batch"""
        results = []

        for doc_path in document_paths:
            doc_name = Path(doc_path).stem
            output_dir = os.path.join(output_base_dir, doc_name)
            os.makedirs(output_dir, exist_ok=True)

            result = self.process_document(doc_path, output_dir)
            results.append(result)

        return results


# ============================================================================
# STEP 2: Chunking & Embedding
# ============================================================================

class DocumentChunker:
    """Smart chunking based on markdown structure"""

    def __init__(self, chunk_size=512, overlap=50):
        self.chunk_size = chunk_size
        self.overlap = overlap

    def chunk_by_markdown_structure(self, markdown_text: str) -> List[Dict]:
        """
        Split markdown by headers and structure
        Keeps tables and code blocks intact
        """
        chunks = []
        lines = markdown_text.split('\n')

        current_chunk = []
        current_size = 0
        chunk_id = 0

        for line in lines:
            # Start new chunk at headers
            if line.startswith('#'):
                if current_chunk:
                    chunks.append({
                        'id': chunk_id,
                        'text': '\n'.join(current_chunk),
                        'size': current_size
                    })
                    chunk_id += 1
                    current_chunk = []
                    current_size = 0

            current_chunk.append(line)
            current_size += len(line)

            # If chunk is too large, split it
            if current_size > self.chunk_size:
                chunks.append({
                    'id': chunk_id,
                    'text': '\n'.join(current_chunk),
                    'size': current_size
                })
                chunk_id += 1
                # Keep overlap
                current_chunk = current_chunk[-self.overlap:] if len(current_chunk) > self.overlap else []
                current_size = sum(len(line) for line in current_chunk)

        # Add remaining chunk
        if current_chunk:
            chunks.append({
                'id': chunk_id,
                'text': '\n'.join(current_chunk),
                'size': current_size
            })

        return chunks


class EmbeddingGenerator:
    """Generate embeddings for text chunks"""

    def __init__(self, model_name='sentence-transformers/all-MiniLM-L6-v2'):
        """
        Initialize embedding model
        Options:
        - sentence-transformers/all-MiniLM-L6-v2 (lightweight, free)
        - BAAI/bge-large-en-v1.5 (better quality, free)
        - OpenAI text-embedding-3-small (API, paid)
        """
        from sentence_transformers import SentenceTransformer
        self.model = SentenceTransformer(model_name)

    def generate_embeddings(self, texts: List[str]) -> List[List[float]]:
        """Generate embeddings for a list of texts"""
        embeddings = self.model.encode(texts, show_progress_bar=True)
        return embeddings.tolist()


# ============================================================================
# STEP 3: Vector Storage
# ============================================================================

class VectorStore:
    """Simple vector store using ChromaDB (local, free)"""

    def __init__(self, collection_name='documents', persist_directory='./chroma_db'):
        import chromadb

        self.client = chromadb.Client(chromadb.Settings(
            persist_directory=persist_directory,
            is_persistent=True
        ))

        self.collection = self.client.get_or_create_collection(
            name=collection_name,
            metadata={"hnsw:space": "cosine"}
        )

    def add_documents(self, chunks: List[Dict], embeddings: List[List[float]], metadata: Dict):
        """Add document chunks to vector store"""

        ids = [f"{metadata['doc_id']}_chunk_{chunk['id']}" for chunk in chunks]
        texts = [chunk['text'] for chunk in chunks]

        # Add metadata to each chunk
        metadatas = [{
            **metadata,
            'chunk_id': chunk['id'],
            'chunk_size': chunk['size']
        } for chunk in chunks]

        self.collection.add(
            ids=ids,
            embeddings=embeddings,
            documents=texts,
            metadatas=metadatas
        )

    def search(self, query_embedding: List[float], top_k=5) -> Dict:
        """Search for similar chunks"""
        results = self.collection.query(
            query_embeddings=[query_embedding],
            n_results=top_k
        )
        return results


# ============================================================================
# STEP 4: RAG Query Engine
# ============================================================================

class RAGQueryEngine:
    """Complete RAG query engine"""

    def __init__(self, vector_store: VectorStore, embedding_generator: EmbeddingGenerator):
        self.vector_store = vector_store
        self.embedding_generator = embedding_generator

    def query(self, question: str, top_k=5) -> Dict:
        """
        Execute RAG query

        Args:
            question: User's question
            top_k: Number of chunks to retrieve

        Returns:
            Dictionary with answer and sources
        """

        # 1. Generate query embedding
        query_embedding = self.embedding_generator.generate_embeddings([question])[0]

        # 2. Search vector store
        search_results = self.vector_store.search(query_embedding, top_k=top_k)

        # 3. Assemble context from retrieved chunks
        context_chunks = search_results['documents'][0]
        metadatas = search_results['metadatas'][0]

        context = "\n\n---\n\n".join(context_chunks)

        # 4. Generate prompt for LLM
        prompt = f"""Context from documents:
{context}

Question: {question}

Please answer the question based only on the context provided above. If the answer is not in the context, say "I don't have enough information to answer that."

Answer:"""

        # 5. Call LLM (you'd integrate OpenAI, Anthropic, or local LLM here)
        # For demo purposes, we'll just return the prompt and context

        return {
            'prompt': prompt,
            'context_chunks': context_chunks,
            'sources': [
                {
                    'doc_id': meta['doc_id'],
                    'source': meta['source'],
                    'chunk_id': meta['chunk_id']
                }
                for meta in metadatas
            ],
            'question': question
        }


# ============================================================================
# COMPLETE RAG PIPELINE
# ============================================================================

class DeepSeekOCRRAGSystem:
    """Complete RAG system with DeepSeek-OCR"""

    def __init__(self):
        print("🚀 Initializing RAG System...")

        # Initialize components
        self.ocr_processor = None  # Lazy load (requires GPU)
        self.chunker = DocumentChunker(chunk_size=512, overlap=50)
        self.embedding_generator = EmbeddingGenerator()
        self.vector_store = VectorStore()
        self.query_engine = RAGQueryEngine(self.vector_store, self.embedding_generator)

        print("✅ RAG System Ready!")

    def ingest_documents(self, document_paths: List[str], output_dir='./processed_docs'):
        """
        Complete ingestion pipeline

        1. Process documents with DeepSeek-OCR
        2. Chunk the extracted text
        3. Generate embeddings
        4. Store in vector database
        """
        print(f"\n📥 Ingesting {len(document_paths)} documents...")

        # Lazy load OCR processor
        if self.ocr_processor is None:
            print("Loading DeepSeek-OCR model...")
            self.ocr_processor = DeepSeekOCRIngestion()

        for doc_path in document_paths:
            print(f"\n📄 Processing: {doc_path}")

            # 1. OCR Processing
            doc_result = self.ocr_processor.process_document(doc_path, output_dir)

            # 2. Chunking
            chunks = self.chunker.chunk_by_markdown_structure(doc_result['text'])
            print(f"   Created {len(chunks)} chunks")

            # 3. Generate embeddings
            chunk_texts = [chunk['text'] for chunk in chunks]
            embeddings = self.embedding_generator.generate_embeddings(chunk_texts)
            print(f"   Generated {len(embeddings)} embeddings")

            # 4. Store in vector DB
            metadata = {
                'doc_id': Path(doc_path).stem,
                'source': doc_path,
                'output_dir': doc_result['output_dir']
            }
            self.vector_store.add_documents(chunks, embeddings, metadata)
            print(f"   ✅ Stored in vector database")

        print("\n✅ All documents ingested!")

    def ask(self, question: str, top_k=5):
        """Ask a question and get RAG-based answer"""
        print(f"\n❓ Question: {question}")

        result = self.query_engine.query(question, top_k=top_k)

        print(f"\n📚 Retrieved {len(result['context_chunks'])} relevant chunks")
        print("\n📎 Sources:")
        for source in result['sources']:
            print(f"   - {source['source']} (chunk {source['chunk_id']})")

        print("\n💬 Prompt for LLM:")
        print(result['prompt'])

        return result


# ============================================================================
# USAGE EXAMPLE
# ============================================================================

if __name__ == "__main__":

    # Initialize RAG system
    rag = DeepSeekOCRRAGSystem()

    # Example 1: Ingest documents
    documents = [
        'invoice_001.pdf',
        'contract_abc.pdf',
        'report_q4_2024.pdf'
    ]

    # Uncomment to run ingestion
    # rag.ingest_documents(documents)

    # Example 2: Query the system
    questions = [
        "What is the total amount on invoice #001?",
        "What are the key terms in contract ABC?",
        "What were the Q4 2024 revenue figures?"
    ]

    for question in questions:
        result = rag.ask(question)
        print("\n" + "="*80 + "\n")


# ============================================================================
# ALTERNATIVE: Using LangChain for simplification
# ============================================================================

"""
# Option with LangChain (simpler):

from langchain.text_splitter import MarkdownHeaderTextSplitter
from langchain.embeddings import OpenAIEmbeddings
from langchain.vectorstores import Chroma
from langchain.chains import RetrievalQA
from langchain.llms import OpenAI

# 1. Process with DeepSeek-OCR (same as above)
ocr_processor = DeepSeekOCRIngestion()
doc_result = ocr_processor.process_document('invoice.pdf', 'output')

# 2. Split by markdown headers
splitter = MarkdownHeaderTextSplitter(
    headers_to_split_on=[("#", "Header 1"), ("##", "Header 2")]
)
chunks = splitter.split_text(doc_result['text'])

# 3. Create vector store
embeddings = OpenAIEmbeddings()
vectorstore = Chroma.from_documents(chunks, embeddings)

# 4. Create RAG chain
qa_chain = RetrievalQA.from_chain_type(
    llm=OpenAI(),
    retriever=vectorstore.as_retriever(),
    chain_type="stuff"
)

# 5. Query
answer = qa_chain.run("What is the total amount?")
"""
