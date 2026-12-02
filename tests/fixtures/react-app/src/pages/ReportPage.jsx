import { useEffect, useState } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { getReport } from '../api.js'
import ReportChart from '../components/ReportChart.jsx'

export default function ReportPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const [report, setReport] = useState(null)
  useEffect(() => { getReport(id).then(setReport) }, [id])
  if (!report) return <p>Loading…</p>
  return (
    <article className="report">
      <h1>{report.title}</h1>
      <ReportChart points={report.points} />
      <button onClick={() => navigate('/')}>Back</button>
    </article>
  )
}
