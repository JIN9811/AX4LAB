#include <QApplication>
#include <QInputDialog>
#include <iostream>
int main(int argc,char** argv) {
  QApplication app(argc,argv);
  bool ok=false;
  int current=argc>1?QString(argv[1]).toInt():5;
  int face=QInputDialog::getInt(nullptr,"Placement face",
    "Face pointing UP:\n1 = +X    2 = -X\n3 = +Y    4 = -Y\n5 = +Z    6 = -Z",
    current,1,6,1,&ok);
  if (!ok) return 1;
  std::cout<<face<<std::endl;
  return 0;
}
