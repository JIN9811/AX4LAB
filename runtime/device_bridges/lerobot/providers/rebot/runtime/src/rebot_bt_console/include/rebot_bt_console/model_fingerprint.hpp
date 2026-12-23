#ifndef REBOT_TEACHING_MODEL_FINGERPRINT_HPP
#define REBOT_TEACHING_MODEL_FINGERPRINT_HPP
#include <algorithm>
#include <cctype>
#include <string>
#include <vector>

namespace rebot_model_fingerprint {
// Keep this helper byte-identical in both recorder and playback packages.
// Preserve all XML bytes except text in ros2_control/joint/state_interface's
// param[name=initial_value]. Those values are measured startup seeds, not model
// identity. A lexical scan avoids XML reserialization and unbounded regex work.
inline std::string stable_urdf(const std::string& xml) {
  auto space=[](char c){return std::isspace(static_cast<unsigned char>(c));};
  auto name_char=[](char c){return std::isalnum(static_cast<unsigned char>(c)) || c=='_' || c=='-' || c==':' || c=='.';};
  auto attribute=[&](size_t at,size_t end,const std::string& wanted){
    while(at<end){
      while(at<end && space(xml[at]))++at;
      const auto begin=at;while(at<end && name_char(xml[at]))++at;
      if(begin==at)return std::string{};
      const auto name=xml.substr(begin,at-begin);
      while(at<end && space(xml[at]))++at;
      if(at==end || xml[at++]!='=')return std::string{};
      while(at<end && space(xml[at]))++at;
      if(at==end || (xml[at]!='\'' && xml[at]!='"'))return std::string{};
      const char quote=xml[at++];const auto start=at;while(at<end && xml[at]!=quote)++at;
      if(at==end)return std::string{};
      if(name==wanted)return xml.substr(start,at-start);
      ++at;
    }return std::string{};
  };
  std::vector<std::string> stack;
  std::string result;result.reserve(xml.size());size_t cursor=0,copied=0;
  while((cursor=xml.find('<',cursor))!=std::string::npos){
    const char* terminator=nullptr;size_t prefix=0;
    if(xml.compare(cursor,4,"<!--")==0){terminator="-->";prefix=4;}
    else if(xml.compare(cursor,9,"<![CDATA[")==0){terminator="]]>";prefix=9;}
    else if(xml.compare(cursor,2,"<?")==0){terminator="?>";prefix=2;}
    if(terminator){const auto end=xml.find(terminator,cursor+prefix);if(end==std::string::npos)return xml;cursor=end+std::char_traits<char>::length(terminator);continue;}
    size_t end=cursor+1;char quote=0;
    for(;end<xml.size();++end){const char c=xml[end];if(quote){if(c==quote)quote=0;}else if(c=='\'' || c=='"')quote=c;else if(c=='>')break;}
    if(end==xml.size())return xml;
    const bool closing=xml[cursor+1]=='/';size_t begin=cursor+1+(closing?1:0),at=begin;
    while(at<end && name_char(xml[at]))++at;
    const auto name=xml.substr(begin,at-begin);
    if(name.empty()){cursor=end+1;continue;}
    size_t last=end;while(last>at && space(xml[last-1]))--last;
    const bool self_closing=last>at && xml[last-1]=='/';
    if(closing){if(stack.empty() || stack.back()!=name)return xml;stack.pop_back();}
    else if(!self_closing){
      if(name=="param" && stack.size()>=3 && stack.back()=="state_interface" && stack[stack.size()-2]=="joint" && stack[stack.size()-3]=="ros2_control" && attribute(at,end,"name")=="initial_value"){
        const auto next=xml.find('<',end+1);
        if(next!=std::string::npos && xml.compare(next,7,"</param")==0 && next+7<xml.size() && (xml[next+7]=='>' || space(xml[next+7]))){
          result.append(xml,copied,end+1-copied);copied=next;
        }
      }
      stack.push_back(name);
    }
    cursor=end+1;
  }
  if(!stack.empty())return xml;
  result.append(xml,copied,std::string::npos);return result;
}
}
#endif
