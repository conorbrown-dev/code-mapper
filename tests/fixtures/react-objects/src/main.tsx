import { createRoot } from 'react-dom/client'
import { createBrowserRouter, RouterProvider, Outlet } from 'react-router-dom'

function Shell() {
  return (<div><header>Shop</header><Outlet /></div>)
}

const Products = () => <ul className="products"></ul>

function ProductDetail() {
  return <div className="product">One product, isn't it nice</div>
}

const Settings: React.FC = () => {
  return <form className="settings"></form>
}

const router = createBrowserRouter([
  {
    path: '/',
    element: <Shell />,
    children: [
      { index: true, element: <Products /> },
      { path: 'products/:id', element: <ProductDetail />, loader: ({ params }) => fetch(`/api/products/${params.id}`) },
      { path: '/settings', Component: Settings },
    ],
  },
])

createRoot(document.getElementById('root')!).render(<RouterProvider router={router} />)
