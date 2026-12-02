const Database = require('better-sqlite3')
const db = new Database('reports.db')
db.exec('CREATE TABLE IF NOT EXISTS reports (id INTEGER PRIMARY KEY, title TEXT, points TEXT)')
module.exports = db
