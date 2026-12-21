-- Tabelas e funções do modo produção (Supabase local, PGVector). Idempotente.
-- Aplicar: .venv/bin/python scripts/load_supabase.py --schema   (ou psql "$SUPABASE_DB_URL" -f este arquivo)
-- Os nomes casam com `production` do config.yml. A dimensão 1536 é a do text-embedding-3-small
-- (llm.embeddings_model); trocar o modelo de embeddings exige recriar as tabelas.

create extension if not exists vector with schema extensions;

-- Documentos (runbooks e documentação): Aula 6, SupabaseVectorStore + match_documents.
create table if not exists documents (
  id bigserial primary key,
  content text,
  metadata jsonb,
  embedding extensions.vector(1536)
);

create or replace function match_documents (
  query_embedding extensions.vector(1536),
  filter jsonb default '{}'
) returns table (id bigint, content text, metadata jsonb, similarity float)
language plpgsql as $$
#variable_conflict use_column
begin
  return query
  select id, content, metadata, 1 - (documents.embedding <=> query_embedding) as similarity
  from documents
  where metadata @> filter
  order by documents.embedding <=> query_embedding;
end;
$$;

-- Memória de longo prazo (LongTermMemory): o id é o memory_id do episódio ou fato (texto).
create table if not exists memory_documents (
  id text primary key,
  content text,
  metadata jsonb,
  embedding extensions.vector(1536)
);

create or replace function match_memory_documents (
  query_embedding extensions.vector(1536),
  filter jsonb default '{}'
) returns table (id text, content text, metadata jsonb, similarity float)
language plpgsql as $$
#variable_conflict use_column
begin
  return query
  select id, content, metadata, 1 - (memory_documents.embedding <=> query_embedding) as similarity
  from memory_documents
  where metadata @> filter
  order by memory_documents.embedding <=> query_embedding;
end;
$$;

-- Só a service_role (chave do servidor) acessa; o RLS fica ligado e sem política para anon.
alter table documents enable row level security;
alter table memory_documents enable row level security;

notify pgrst, 'reload schema';
