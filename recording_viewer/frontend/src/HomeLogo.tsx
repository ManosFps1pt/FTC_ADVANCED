export function HomeLogo() {
  return <a className="home-logo" href={window.location.pathname} aria-label="Talos home" title="Home">
    <img src={`${import.meta.env.BASE_URL}talos-logo.png`} alt="Talos" />
  </a>;
}
