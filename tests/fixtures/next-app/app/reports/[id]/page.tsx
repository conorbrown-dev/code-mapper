export default async function ReportPage({ params }: { params: { id: string } }) {
  const res = await fetch(`http://localhost:3000/api/reports`)
  return <article className="report">Report {params.id}</article>
}
