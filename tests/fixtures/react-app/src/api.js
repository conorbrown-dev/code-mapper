// Talks to the Express server in server/index.js.
export async function listReports() {
  const res = await fetch('/api/reports')
  return res.json()
}

export async function getReport(id) {
  const res = await fetch(`/api/reports/${id}`)
  return res.json()
}
