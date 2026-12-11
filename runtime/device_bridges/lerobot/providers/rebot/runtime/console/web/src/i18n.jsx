import {createContext,useCallback,useContext,useEffect,useMemo,useState} from 'react';
import {localizeMessage,translate} from './locale';
const LOCALE_KEY='ax4lab-console-locale-v1';
const defaultValue={locale:'ko',setLocale:()=>{},t:(key,values)=>translate('ko',key,values),message:value=>localizeMessage('ko',value)};
const LocaleContext=createContext(defaultValue);
export function LocaleProvider({children}) {
 const [locale,setLocale]=useState(()=>{try{return localStorage.getItem(LOCALE_KEY)==='en'?'en':'ko';}catch{return 'ko';}});
 useEffect(()=>{document.documentElement.lang=locale;try{localStorage.setItem(LOCALE_KEY,locale);}catch{/* Storage can be unavailable. */}},[locale]);
 const t=useCallback((key,values)=>translate(locale,key,values),[locale]);
 const message=useCallback(value=>localizeMessage(locale,value),[locale]);
 const value=useMemo(()=>({locale,setLocale,t,message}),[locale,t,message]);
 return <LocaleContext.Provider value={value}>{children}</LocaleContext.Provider>;
}
export const useLocale=()=>useContext(LocaleContext);
