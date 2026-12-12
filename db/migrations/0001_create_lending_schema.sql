-- E1-1: the lending schema and the shared updated_at trigger function.
-- Every table in lending.* lives here, separate from public and the tracking table.

CREATE SCHEMA lending;

-- Keeps updated_at honest: any UPDATE stamps the row with the transaction time,
-- even if the caller forgot to set it. dbt snapshots rely on this column (E2).
CREATE FUNCTION lending.set_updated_at() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END;
$$;
