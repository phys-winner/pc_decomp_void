#include <fstream>
#include <iostream>
#include <string>
#include "../native/settings_regex.h"

int main(int argc,char **argv) {
    if(argc!=2)return 64;
    std::ifstream input(argv[1]);std::string line;
    if(!input)return 65;
    while(std::getline(input,line)) {
        const auto separator=line.find('\t');
        if(separator==std::string::npos)return 66;
        std::cout << void_settings_regex_match(line.substr(0,separator).c_str(),line.substr(separator+1).c_str()) << '\n';
    }
    return 0;
}
