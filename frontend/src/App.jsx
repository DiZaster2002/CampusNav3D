import { useEffect, useState } from 'react';
import { BrowserRouter, Routes, Route } from 'react-router-dom';
import { initApiConfig } from './config';
import { ProtectedRoute } from './ProtectedRoute';
import { Login } from './Login';
import { Admin } from './Admin';
import { CampusMap } from './CampusMap';
import { CampusesService, BuildingsService, FloorsService, SpacesService, OpenAPI } from './api';

initApiConfig();

function Home() {
  const [campuses, setCampuses] = useState([]);
  const [allBuildings, setAllBuildings] = useState([]);
  const [allFloors, setAllFloors] = useState([]);
  const [allSpaces, setAllSpaces] = useState([]);
  const [allPortals, setAllPortals] = useState([]);
  const [allVConns, setAllVConns] = useState([]);
  
  const [selectedCampusId, setSelectedCampusId] = useState('');
  const [selectedBuildingId, setSelectedBuildingId] = useState('');
  const [selectedFloorId, setSelectedFloorId] = useState('');
  
  const [buildings, setBuildings] = useState([]);
  const [floors, setFloors] = useState([]);
  
  const [activeGeoData, setActiveGeoData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  // 1. Cargar Campus y la lista global de Planos desde Django al iniciar
  useEffect(() => {
    Promise.all([
      CampusesService.campusesList(), BuildingsService.buildingsList(), FloorsService.floorsList(),
      SpacesService.spacesList(),
      fetch(`${OpenAPI.BASE}/api/portals/`).then((response) => response.ok ? response.json() : []),
      fetch(`${OpenAPI.BASE}/api/vconns/`).then((response) => response.ok ? response.json() : []),
    ])
      .then(([campusResponse, buildingResponse, floorResponse, spaceResponse, portalResponse, vconnResponse]) => {
        // Formatear la lista de campus
        const campusList = campusResponse?.features || (Array.isArray(campusResponse) ? campusResponse : []);
        setCampuses(campusList);
        setAllBuildings(buildingResponse?.features || buildingResponse?.results || buildingResponse || []);
        setAllFloors(floorResponse?.features || floorResponse?.results || floorResponse || []);
        setAllSpaces(spaceResponse?.features || spaceResponse?.results || spaceResponse || []);
        setAllPortals(portalResponse?.features || portalResponse?.results || portalResponse || []);
        setAllVConns(vconnResponse?.features || vconnResponse?.results || vconnResponse || []);

        setLoading(false);
      })
      .catch((err) => {
        console.error('Error al inicializar datos:', err);
        setError('No se pudo conectar con el servidor espacial.');
        setLoading(false);
      });
  }, []);

  // 2. Al cambiar de Campus -> Enfocar en el mapa y filtrar edificios/planos disponibles
  const handleSelectCampus = (campusId) => {
    setSelectedCampusId(campusId);
    setSelectedBuildingId('');
    setSelectedFloorId('');
    setFloors([]);

    if (!campusId) return;

    // Buscar la geometría del campus seleccionado
    const selectedCampus = campuses.find((c) => String(c.id) === String(campusId));
    const campusBuildings = allBuildings.filter((building) => String(building.campus) === String(campusId));
    setActiveGeoData({ features: [selectedCampus, ...campusBuildings].filter(Boolean) });
    // Extraer edificios o asociar los planos filtrados por campus
    setBuildings(campusBuildings);
  };

  // 3. Al cambiar de Edificio -> Asignar los planos reales encontrados en la BBDD
  const handleSelectBuilding = (buildingId) => {
    setSelectedBuildingId(buildingId);
    setSelectedFloorId('');

    if (!buildingId) return;

    const buildingFloors = allFloors.filter((floor) => String(floor.building) === String(buildingId));
    setFloors(buildingFloors.map((floor) => ({ ...floor, rawPlanData: floor })));
    const selectedBuilding = allBuildings.find((building) => String(building.id) === String(buildingId));
    setActiveGeoData(selectedBuilding ? { features: [selectedBuilding] } : null);
  };

  // 4. Al cambiar de Planta -> Cargar el GeoJSON correspondiente
  const handleSelectFloor = (floorId) => {
    setSelectedFloorId(floorId);
    if (!floorId) return;

    setLoading(true);
    setError(null);

    // Buscar si el plano ya se encuentra cargado en memoria o realizar la consulta por ID
    const selectedFloorObj = floors.find((f) => String(f.id) === String(floorId));

    if (selectedFloorObj?.rawPlanData) {
      // Cargar la geometría GeoJSON directamente
      const spaces = allSpaces.filter((space) => String(space.floor) === String(floorId));
      const portals = allPortals.filter((portal) => String(portal.floor) === String(floorId));
      const vconns = allVConns.filter((vconn) => spaces.some((space) => String(space.id) === String(vconn.space)));
      setActiveGeoData({ features: [selectedFloorObj.rawPlanData, ...spaces, ...portals, ...vconns] });
      setLoading(false);
    } else {
      setLoading(false);
    }
  };

  return (
    <div style={{ padding: '20px', fontFamily: 'sans-serif' }}>
      <header style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '15px' }}>
        <h1 style={{ margin: 0, fontSize: '22px' }}>CampusNav3D</h1>

        {/* Desplegables en cascada: Campus -> Edificio -> Planta */}
        <div style={{ display: 'flex', gap: '10px' }}>
          <select 
            value={selectedCampusId} 
            onChange={(e) => handleSelectCampus(e.target.value)}
            style={{ padding: '8px', borderRadius: '4px', border: '1px solid #ccc' }}
          >
            <option value="">-- Seleccionar Campus --</option>
            {campuses.map((c) => (
              <option key={c.id} value={c.id}>
                {c.properties?.name || c.name || `Campus ${c.id}`}
              </option>
            ))}
          </select>

          <select 
            value={selectedBuildingId} 
            onChange={(e) => handleSelectBuilding(e.target.value)}
            disabled={!selectedCampusId}
            style={{ padding: '8px', borderRadius: '4px', border: '1px solid #ccc' }}
          >
            <option value="">-- Seleccionar Edificio --</option>
            {buildings.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name || `Edificio ${b.id}`}
              </option>
            ))}
          </select>

          <select 
            value={selectedFloorId} 
            onChange={(e) => handleSelectFloor(e.target.value)}
            disabled={!selectedBuildingId}
            style={{ padding: '8px', borderRadius: '4px', border: '1px solid #ccc' }}
          >
            <option value="">-- Seleccionar Planta --</option>
            {floors.map((f) => (
              <option key={f.id} value={f.id}>
                {f.name}
              </option>
            ))}
          </select>
        </div>
      </header>

      {loading && <p style={{ fontSize: '14px', color: '#666' }}>Cargando capa espacial...</p>}
      {error && <p style={{ color: 'red', fontSize: '14px' }}>{error}</p>}

      {!loading && activeGeoData && (
        <CampusMap geojson={activeGeoData} />
      )}
    </div>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<Home />} />
        <Route path="/login" element={<Login />} />
        <Route element={<ProtectedRoute />}>
          <Route path="/admin" element={<Admin />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}
