import sqlite3

db = r"D:\CI ressources\Projet info CI\Planificateur_AI_Dev\Backend\db.sqlite3"
conn = sqlite3.connect(db)
cursor = conn.cursor()

tables = [
    "planning_semestre",
    "planning_matiere",
    "planning_enseignement",
    "planning_disponibiliteprofesseur",
    "planning_planning",
    "planning_seance",
    "planning_contraintefixe"
]

for table in tables:
    print("\n" + "=" * 60)
    print("TABLE :", table)

    cursor.execute(f'PRAGMA table_info("{table}")')
    print("COLONNES :", cursor.fetchall())

    cursor.execute(f'SELECT COUNT(*) FROM "{table}"')
    print("NOMBRE DE LIGNES :", cursor.fetchone()[0])

    cursor.execute(f'PRAGMA foreign_key_list("{table}")')
    print("CLES ETRANGERES :", cursor.fetchall())

conn.close()
