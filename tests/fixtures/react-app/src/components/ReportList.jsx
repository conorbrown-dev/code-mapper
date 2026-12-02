import { Link } from 'react-router-dom'

export default function ReportList({ reports }) {
  if (!reports.length) return <p>There aren't any reports yet.</p>
  return (
    <ul className="report-list">
      {reports.map(r => (
        <li key={r.id}><Link to={`/reports/${r.id}`}>{r.title}</Link></li>
      ))}
    </ul>
  )
}
