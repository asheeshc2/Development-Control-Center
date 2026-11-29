# Obsidian integration

The Control Center writes to a dedicated folder inside the configured vault:

- Vault: /opt/obsidian-vault
- Folder: AI-Development-Control-Center

The existing IT_Service_Helpdesk notes are not modified.

The initial architecture, roadmap, implementation status, PostgreSQL notes and review findings are copied into this folder. The dashboard's Export to Obsidian action writes one task note or a project note. Exported notes include frontmatter IDs so filenames and references remain traceable.

Configure CC_OBSIDIAN_VAULT and CC_OBSIDIAN_FOLDER in data/control-center.env. The API validates the resolved destination remains inside the vault and writes notes atomically.
