import { Link } from 'react-router-dom'

export default function NavBar() {
  return (
    <nav className="nav">
      <Link to="/">Home</Link>
      <p>Don't forget to save your report / it's easy.</p>
      <Link to="/reports/1">Latest report</Link>
    </nav>
  )
}
