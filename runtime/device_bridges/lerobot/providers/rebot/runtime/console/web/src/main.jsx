import React from 'react';
import {createRoot} from 'react-dom/client';
import '@xyflow/react/dist/style.css';
import './manipulation_ui.css';
import './styles.css';
import './editor.css';
import App from './App';
createRoot(document.getElementById('root')).render(<React.StrictMode><App/></React.StrictMode>);
