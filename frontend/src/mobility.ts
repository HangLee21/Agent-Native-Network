/* Dev-only entry for the mobility demo. Deliberately absent from the production build inputs. */
import './styles/base.css'
import { createApp } from 'vue'
import MobilityDemo from './views/MobilityDemo.vue'

createApp(MobilityDemo).mount('#app')
