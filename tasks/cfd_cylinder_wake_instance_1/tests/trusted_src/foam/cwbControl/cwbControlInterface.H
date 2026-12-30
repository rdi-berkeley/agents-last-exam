/*---------------------------------------------------------------------------*\
    Cylinder Wake benchmark - synchronous CFD <-> controller interface
    OpenFOAM-12 (openfoam.org)

Class
    Foam::functionObjects::cwbControlInterface

Description
    Every `controlInterval` time steps (from `controlStart`) this function
    object samples the public sensors of the *current* flow state, sends them
    as one text line to an external controller through a named pipe and blocks
    until the controller answers with the next actuation command alpha
    (alpha = omega D / (2 U_ref)).  The solver process, its time-integration
    history and the controller process all stay alive for the whole run: no
    restart happens between control actions.

    Actuator model (public): a command issued at t_k is reached by a linear
    ramp over one control period, alpha(t) = alpha(t_k) + (alpha_cmd -
    alpha(t_k)) (t - t_k)/T_c for t in [t_k, t_k + T_c].  Before each solver
    step the angular velocity of the next time level is stored in the
    registered field "cwbOmega", read by the cwbRotatingCylinder wall
    condition.

    Messages (one line each, space separated, full precision):
        solver -> controller:  OBS k t alpha ux_1 uy_1 .. ux_N uy_N p_1 .. p_M Fx Fy Mz
        controller -> solver:  ACT alpha      |  STOP
        solver -> controller:  END t          (at the end of the run)
    Velocities [m/s] are cellPoint-interpolated; tap pressures are
    rho * kinematic pressure [Pa]; Fx, Fy [N] and Mz [N m] are the pressure +
    viscous force and moment of the fluid on the patch about `origin`.

    Mode `function` replaces the pipe by an open-loop command Function1
    `alphaCommand` (time in s), used for interface verification.

    The applied alpha(t) of every time level is written to
    postProcessing/<name>/<startTime>/actuation.dat; the ramp state is saved
    in <time>/uniform/cwbControlState at write times and read back on restart.

\*---------------------------------------------------------------------------*/

#ifndef cwbControlInterface_H
#define cwbControlInterface_H

#include "fvMeshFunctionObject.H"
#include "Function1.H"
#include "OFstream.H"
#include "point.H"
#include "pointField.H"
#include "uniformDimensionedFields.H"
#include <fstream>
#include <memory>

namespace Foam
{
namespace functionObjects
{

class cwbControlInterface
:
    public fvMeshFunctionObject
{
    // Private Data

        word patchName_;
        label patchi_;
        vector origin_;
        scalar omegaPerAlpha_;
        label interval_;
        scalar start_;
        scalar rho_;
        word mode_;
        fileName obsPipe_;
        fileName actPipe_;
        autoPtr<Function1<scalar>> alphaCommand_;

        List<point> probes_;
        labelList probeCells_;
        List<point> taps_;
        labelList tapCells_;

        // Ramp state
        scalar alpha0_;
        scalar alpha1_;
        scalar t0_;
        scalar t1_;

        label startIndex_;
        label nCommands_;
        bool stopped_;

        std::unique_ptr<std::ofstream> obs_;
        std::unique_ptr<std::ifstream> act_;
        autoPtr<OFstream> actuationLog_;

        uniformDimensionedScalarField* omegaFieldPtr_;


    // Private Member Functions

        scalar alphaAt(const scalar t) const;
        void findCells();
        void openPipes();
        void calcForce(vector& F, vector& M) const;
        scalar command(const scalar t);
        void readState();


public:

    TypeName("cwbControlInterface");

    cwbControlInterface
    (
        const word& name,
        const Time& runTime,
        const dictionary& dict
    );

    cwbControlInterface(const cwbControlInterface&) = delete;

    virtual ~cwbControlInterface();

    virtual bool read(const dictionary&);

    virtual wordList fields() const;

    virtual bool execute();

    virtual bool write();

    virtual bool end();

    void operator=(const cwbControlInterface&) = delete;
};

} // End namespace functionObjects
} // End namespace Foam

#endif
