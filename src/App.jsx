import { BrowserRouter, Routes, Route, Navigate, useLocation } from 'react-router-dom';
import { useEffect } from 'react';
import { AuthProvider, useAuth } from './context/AuthContext';
import ProtectedRoute from './components/ProtectedRoute';
import PublicOnlyRoute from './components/PublicOnlyRoute';
import Navbar from './components/Navbar';
import Footer from './components/Footer';
import { getDashboardPath } from './services/roles';

// Pages
import Home from './pages/Home';
import Login from './pages/Login';
import Register from './pages/Register';
import SelectRole from './pages/SelectRole';
import Dashboard from './pages/Dashboard';
import Diagnose from './pages/Diagnose';
import Results from './pages/Results';
import History from './pages/History';
import PlantDatabase from './pages/PlantDatabase';
import FAQ from './pages/FAQ';
import Feedback from './pages/Feedback';
import Blog from './pages/Blog';
import LiveChat from './pages/LiveChat';
import DirectModel from './pages/DirectModel';
import NotFound from './pages/NotFound';

const PAGE_TITLES = {
  '/': 'Home',
  '/login': 'Sign In',
  '/register': 'Create Account',
  '/select-role': 'Select Role',
  '/dashboard': 'Dashboard',
  '/dashboard/farmer': 'Farmer Dashboard',
  '/dashboard/agriculturist': 'Agriculturist Dashboard',
  '/dashboard/scientist': 'Scientist Dashboard',
  '/diagnose': 'Diagnose a Plant',
  '/history': 'Diagnosis History',
  '/plants': 'Plant Library',
  '/faq': 'Frequently Asked Questions',
  '/blog': 'Field Journal',
  '/feedback': 'Feedback',
  '/chat': 'Live Chat',
  '/model': 'Direct Model',
};

function PageTitle() {
  const { pathname } = useLocation();

  useEffect(() => {
    const pageTitle = pathname.startsWith('/results/')
      ? 'Diagnosis Results'
      : PAGE_TITLES[pathname] || 'Page Not Found';

    document.title = `${pageTitle} | AgriDiag`;
  }, [pathname]);

  return null;
}

function DashboardRedirect() {
  const { user } = useAuth();
  return <Navigate to={getDashboardPath(user?.role)} replace />;
}

export default function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <PageTitle />
        <div className="app-layout">
          <Navbar />
          <main className="main-content">
            <Routes>
              {/* Public routes */}
              <Route path="/" element={<Home />} />
              <Route path="/faq" element={<FAQ />} />
              <Route path="/blog" element={<Blog />} />
              <Route path="/plants" element={<PlantDatabase />} />

              {/* Public-only routes (redirect authenticated users to their dashboard) */}
              <Route element={<PublicOnlyRoute />}>
                <Route path="/login" element={<Login />} />
                <Route path="/register" element={<Register />} />
              </Route>

              {/* Role selection for new Google users */}
              <Route element={<ProtectedRoute requireRole={false} />}>
                <Route path="/select-role" element={<SelectRole />} />
              </Route>

              {/* Role-specific dashboards */}
              <Route element={<ProtectedRoute allowedRoles={['FARMER']} />}>
                <Route path="/dashboard/farmer" element={<Dashboard />} />
              </Route>
              <Route element={<ProtectedRoute allowedRoles={['AGRICULTURIST']} />}>
                <Route path="/dashboard/agriculturist" element={<Dashboard />} />
              </Route>
              <Route element={<ProtectedRoute allowedRoles={['SCIENTIST']} />}>
                <Route path="/dashboard/scientist" element={<Dashboard />} />
              </Route>

              {/* Protected routes */}
              <Route element={<ProtectedRoute />}>
                <Route path="/dashboard" element={<DashboardRedirect />} />
                <Route path="/diagnose" element={<Diagnose />} />
                <Route path="/results/:id" element={<Results />} />
                <Route path="/history" element={<History />} />
                <Route path="/feedback" element={<Feedback />} />
                <Route path="/chat" element={<LiveChat />} />
                <Route path="/model" element={<DirectModel />} />
              </Route>

              {/* Fallback */}
              <Route path="*" element={<NotFound />} />
            </Routes>
          </main>
          <Footer />
        </div>
      </BrowserRouter>
    </AuthProvider>
  );
}
