import { useEffect, useState } from 'react'
import { listReports } from '../api.js'
import ReportList from '../components/ReportList.jsx'

export default function Home() {
  const [reports, setReports] = useState([])
  useEffect(() => { listReports().then(setReports) }, [])
  return (
    <section className="home">
      <h1>All reports</h1>
      <ReportList reports={reports} />
    </section>
  )
}
