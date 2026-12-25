import { BrowserRouter } from 'react-router-dom';
import { AuthProvider } from './context/AuthContext';
import { BackendStatusProvider } from './context/BackendStatusContext';
import { AppRoutes } from './routes/AppRoutes';

export function App() {
  return (
    <BrowserRouter>
      <BackendStatusProvider>
        <AuthProvider>
          <AppRoutes />
        </AuthProvider>
      </BackendStatusProvider>
    </BrowserRouter>
  );
}

export default App;
