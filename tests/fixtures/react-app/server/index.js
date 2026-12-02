const express = require('express')
const db = require('./db')

const app = express()

function listReports(req, res) {
  res.json(db.prepare('SELECT id, title FROM reports').all())
}

app.get('/api/reports', listReports)
app.get('/api/reports/:id', (req, res) => {
  res.json(db.prepare('SELECT * FROM reports WHERE id = ?').get(req.params.id))
})

app.listen(3001)
