CREATE TABLE IF NOT EXISTS memory_nodes (
    node_id INTEGER PRIMARY KEY AUTOINCREMENT,
    role_id TEXT NOT NULL, memory_id TEXT NOT NULL,
    net_zone INTEGER NOT NULL DEFAULT 1, status TEXT NOT NULL DEFAULT 'current',
    UNIQUE(role_id, memory_id)
);
CREATE INDEX IF NOT EXISTS idx_memory_nodes_role_zone ON memory_nodes(role_id,net_zone,status,memory_id);
CREATE TABLE IF NOT EXISTS memory_links (
    src_id INTEGER NOT NULL REFERENCES memory_nodes(node_id),
    dst_id INTEGER NOT NULL REFERENCES memory_nodes(node_id),
    vis_code INTEGER NOT NULL, edge_code INTEGER NOT NULL, weight REAL NOT NULL DEFAULT 0.8,
    valid_from TEXT, valid_to TEXT, evidence_ref TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY(src_id,dst_id,edge_code)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_memory_links_out ON memory_links(src_id,vis_code,weight DESC,dst_id,edge_code);
CREATE INDEX IF NOT EXISTS idx_memory_links_in ON memory_links(dst_id,vis_code,weight DESC,src_id,edge_code);
