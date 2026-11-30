import React from 'react';

export default class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, errorMessage: '' };
  }

  static getDerivedStateFromError(error) {
    return {
      hasError: true,
      errorMessage: error?.message || 'Beklenmeyen bir arayüz hatası oluştu.',
    };
  }

  componentDidCatch(error, info) {
    // Keep diagnostic info in local console for debugging without external telemetry
    console.error('HydroSection UI ErrorBoundary:', error, info);
  }

  handleReset = () => {
    this.setState({ hasError: false, errorMessage: '' });
  };

  render() {
    if (this.state.hasError) {
      return (
        <div className="app-shell">
          <div className="card" style={{ maxWidth: 640, margin: '40px auto' }}>
            <h2 style={{ marginTop: 0, color: '#991b1b' }}>Arayüz Kurtarma Ekranı</h2>
            <p className="muted">
              Görünüm oluşturulurken beklenmeyen bir hata oluştu. Otomatik kaydedilmiş taslağınız yerel
              veritabanında korunur.
            </p>
            <div className="alert-card danger" style={{ marginBottom: 14 }}>
              <span>{this.state.errorMessage}</span>
            </div>
            <div style={{ display: 'flex', gap: 10 }}>
              <button type="button" className="btn btn-primary" onClick={this.handleReset}>
                Görünümü Yeniden Dene
              </button>
              <button type="button" className="btn btn-outline" onClick={() => window.location.reload()}>
                Sayfayı Yenile
              </button>
            </div>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
