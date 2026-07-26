import { createContext, useContext, useState } from 'react'

const ROLES = {
  reception: { label: 'קבלה', name: 'יעל כהן', initials: 'י.כ' },
  manager: { label: 'מנהל', name: 'דוד לוי', initials: 'ד.ל' },
}

const RoleContext = createContext(null)

export function RoleProvider({ children }) {
  const [role, setRole] = useState('reception')
  const toggleRole = () => setRole((r) => (r === 'reception' ? 'manager' : 'reception'))
  return (
    <RoleContext.Provider value={{ role, roleInfo: ROLES[role], toggleRole }}>
      {children}
    </RoleContext.Provider>
  )
}

export function useRole() {
  return useContext(RoleContext)
}
