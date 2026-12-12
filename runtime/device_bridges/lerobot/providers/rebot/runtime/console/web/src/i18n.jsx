import {createContext,useContext} from 'react';
import {localizeMessage,translate} from './locale';

const english={
 locale:'en',
 t:(key,values)=>translate('en',key,values),
 message:value=>localizeMessage('en',value),
};
const LocaleContext=createContext(english);
export function LocaleProvider({children}) {
 return <LocaleContext.Provider value={english}>{children}</LocaleContext.Provider>;
}
export const useLocale=()=>useContext(LocaleContext);
