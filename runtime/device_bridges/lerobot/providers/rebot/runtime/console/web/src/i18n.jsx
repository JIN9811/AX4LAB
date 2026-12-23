import {createContext,useContext,useEffect,useMemo,useState} from 'react';
import {displayLabel,localizeMessage,translate} from './locale';

const LOCALE_KEY='ax4lab-console-locale-v1';
function readLocale() {
 try {return localStorage.getItem(LOCALE_KEY)==='ko'?'ko':'en';}
 catch {return 'en';}
}
function language(locale,setLocale) {
 return {
  locale,setLocale,
  t:(key,values)=>translate(locale,key,values),
  message:value=>localizeMessage(locale,value),
  displayLabel:locale==='en'?displayLabel:value=>value,
 };
}
const LocaleContext=createContext(language('en',()=>{}));
export function LocaleProvider({children}) {
 const [locale,setLocale]=useState(readLocale);
 useEffect(()=>{
  document.documentElement.lang=locale;
  try {localStorage.setItem(LOCALE_KEY,locale);} catch {/* Keep the selection in this tab. */}
 },[locale]);
 const value=useMemo(()=>language(locale,setLocale),[locale]);
 return <LocaleContext.Provider value={value}>{children}</LocaleContext.Provider>;
}
export const useLocale=()=>useContext(LocaleContext);

export function LocaleSwitch() {
 const {locale,setLocale}=useLocale();
 return <div className="locale-switch" role="group" aria-label="Language / 언어">
  {['ko','en'].map(code=><button type="button" key={code} lang={code}
   aria-pressed={locale===code} onClick={()=>setLocale(code)}>{code.toUpperCase()}</button>)}
 </div>;
}
